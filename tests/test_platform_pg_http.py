"""HTTP parity and migrations for the isolated PostgreSQL chat slice.

Requires explicit PG_SLICE_TEST_URL; each test creates and drops its own schema.
"""
import asyncio
import base64
import copy
import http.client
import importlib.util
import json
import os
import sqlite3
import threading
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode

import web_core
import unittest
from contextlib import closing
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import test_invoice_independent as fixture
import trading
import web

try:
    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
except ModuleNotFoundError:
    create_async_engine = None

KEY = 'a' * 43
HOST = 'agent-gateway.invalid'


@unittest.skipUnless(create_async_engine and importlib.util.find_spec('fastapi') and os.getenv('PG_SLICE_TEST_URL'),
                     'requires explicit isolated PostgreSQL test database and platform dependencies')
class PostgreSQLHTTPParity(unittest.IsolatedAsyncioTestCase):
    cli = fixture.InvoiceIndependent.cli

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.root = base / 'v1'
        self.cli('init')
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.executescript(web_core.V2)
        target = base / 'v3'
        web_core.migrate_copy(self.root, target)
        self.root = target

    async def asyncSetUp(self):
        import platform_pg_api
        import platform_pg_migrate
        self.migration = platform_pg_migrate
        self.schema = 'test_http_' + uuid4().hex
        url = make_url(os.environ['PG_SLICE_TEST_URL'])
        if url.drivername != 'postgresql+asyncpg' or not url.database:
            raise ValueError('PG_SLICE_TEST_URL must identify an async PostgreSQL test database')
        self.admin = create_async_engine(url, hide_parameters=True)
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {self.schema}'))
        self.engine = create_async_engine(url, hide_parameters=True, connect_args={'server_settings': {'search_path': self.schema}})
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        await self.migration.migrate(self.engine)
        self.server = web.ThreadingHTTPServer(('127.0.0.1', 0), web.Handler)
        self.server.root = self.root
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.app = platform_pg_api.create_app(self.sessions)
        self.environment = patch.dict(os.environ, {'AGENT_API_KEY': KEY, 'AGENT_API_PROXY_HOST': HOST})
        self.environment.start()

    async def asyncTearDown(self):
        self.environment.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        await self.engine.dispose()
        async with self.admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA {self.schema} CASCADE'))
        await self.admin.dispose()

    async def asgi(self, path, payload, headers, method='POST', response_headers=None, raw=False, lose_response=False):
        body = json.dumps(payload).encode()
        headers = {'host': HOST, 'content-type': 'application/json', 'content-length': str(len(body)), **headers}
        messages = []
        async def receive():
            return {'type': 'http.request', 'body': body, 'more_body': False}
        async def send(message):
            if lose_response:
                raise ConnectionError('response lost')
            messages.append(message)
        path, _, query = path.partition('?')
        await self.app({'type': 'http', 'method': method, 'path': path, 'scheme': 'http',
                        'query_string': query.encode(), 'raw_path': path.encode(), 'headers': [(k.encode(), v.encode()) for k, v in headers.items()]}, receive, send)
        if response_headers is not None:
            response_headers.update({name.decode(): value.decode() for name, value in messages[0]['headers']})
        response = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
        return messages[0]['status'], response if raw else json.loads(response)

    def legacy(self, path, payload, headers):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            conn.request('POST', path, json.dumps(payload), {'Host': HOST, 'Content-Type': 'application/json', **headers})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    async def compare(self, path, payload, headers, status):
        old = self.legacy(path, payload, headers)
        new = await self.asgi(path, payload, {k.lower(): v for k, v in headers.items()})
        self.assertEqual(old, new)
        self.assertEqual(old[0], status, old)
        return new[1]

    async def test_message_show_matches_sqlite_and_validates_original(self):
        from fastapi_search import create_app

        source_root = self.root.parent / 'pg-files'
        source_root.mkdir()
        folder = source_root / 'incoming'
        folder.mkdir()
        message_text = 'Исходник\nSection two'
        original = message_text.encode()
        (source_root.parent / 'outside.txt').write_bytes(original)
        digest = trading.sha(original)
        files = {
            'valid.txt': original,
            'corrupt.txt': b'changed',
            'db-mismatch.txt': original,
            'no-attachment.txt': original,
        }
        legacy_folder = self.root / 'incoming'
        legacy_folder.mkdir()
        for filename, content in files.items():
            (folder / filename).write_bytes(content)
            (legacy_folder / filename).write_bytes(content)
        rows = [
            ('incoming/valid.txt', message_text, 'nested/invoice.txt', 'attachment.bin'),
            ('incoming/corrupt.txt', message_text, None, None),
            ('incoming/db-mismatch.txt', 'Modified database row', None, None),
            ('incoming/no-attachment.txt', message_text, None, None),
            ('incoming/missing.txt', message_text, None, None),
            ('../outside.txt', message_text, None, None),
        ]
        statement = """
            INSERT INTO messages(id, chat_id, date, time, author, version, text, path, sha256,
                                 source_file, source_copy_path, source_copy_sha256, registered_at)
            VALUES(:id, 1, '2026-11-18', '09:30', 'Автор', 2, :text, :path, :digest,
                   :source_file, :copy_path, :copy_sha, '2026-11-18T09:30:00')
        """
        parameters = [
            {'id': idx, 'text': content, 'path': path, 'digest': digest,
             'source_file': attached_name, 'copy_path': attached_path,
             'copy_sha': trading.sha(b'attachment') if attached_path else None}
            for idx, (path, content, attached_name, attached_path) in enumerate(rows, 1)
        ]
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute("INSERT INTO chats(id, name) VALUES (1, 'Fixture')")
            db.executemany(statement, parameters)
            db.commit()
        async with self.engine.begin() as conn:
            await conn.execute(text("INSERT INTO chats(id, name) VALUES (1, 'Fixture')"))
            await conn.execute(text(statement), parameters)

        query = '/agent/v1/query'
        auth = {'Authorization': 'Bearer ' + KEY}
        envelope = lambda identifier: {'command': 'message-show', 'payload': {'message_id': identifier}}
        self.assertEqual((await self.asgi(query, envelope(1), {'authorization': auth['Authorization']}))[0], 422)
        self.app = create_app(self.root, 18765, pg_sessions=self.sessions, source_root=source_root)
        await self.compare(query, envelope(1), {}, 401)
        await self.compare(query, envelope(1), {**auth, 'Host': 'wrong'}, 401)
        result = await self.compare(query, envelope(1), auth, 200)
        self.assertEqual(result, {
            'id': 1, 'text': message_text, 'date': '2026-11-18', 'time': '09:30', 'author': 'Автор',
            'chat_id': 1, 'version': 2, 'attachment': {'name': 'invoice.txt', 'sha256': trading.sha(b'attachment')},
        })
        self.assertIsNone((await self.compare(query, envelope(4), auth, 200))['attachment'])
        for identifier in (2, 3, 5, 6, 999, '1', True, 2**63):
            with self.subTest(identifier=identifier):
                await self.compare(query, envelope(identifier), auth, 422)
        await self.compare(query, {'command': 'message-show', 'payload': {'message_id': 1, 'path': 'incoming/valid.txt'}}, auth, 422)
        await self.compare('/agent/v1/execute', envelope(1), {**auth, 'Idempotency-Key': 'msg_readonly_0001'}, 422)

        # Removing the PG file must not fall back to the legacy root.
        (folder / 'valid.txt').unlink()
        self.assertEqual((await self.asgi(query, envelope(1), {'authorization': auth['Authorization']}))[0], 422)
        async with self.engine.begin() as conn:
            self.assertEqual((await conn.execute(text('SELECT count(*) FROM messages'))).scalar_one(), len(rows))
            self.assertEqual((await conn.execute(text('SELECT count(*) FROM operations'))).scalar_one(), 0)
            self.assertEqual((await conn.execute(text('SELECT count(*) FROM history'))).scalar_one(), 0)
            await conn.execute(text('UPDATE platform_schema_version SET version=99'))
        with patch('platform_pg_messages.message_show', side_effect=AssertionError('schema check must run first')):
            self.assertEqual((await self.asgi(query, envelope(1), {'authorization': auth['Authorization']}))[0], 503)

    async def test_chat_http_auth_replay_conflicts_and_validation(self):
        auth = {'Authorization': 'Bearer ' + KEY}
        write = {**auth, 'Idempotency-Key': 'http_parity_00001'}
        command = {'command': 'chat', 'payload': {'name': 'HTTP parity', 'platform': 'telegram'}}
        await self.compare('/agent/v1/execute', command, {}, 401)
        await self.compare('/agent/v1/execute', command, {'Authorization': 'Bearer ' + 'b'*43}, 401)
        await self.compare('/agent/v1/execute', command, {**auth, 'Host': 'wrong'}, 401)
        await self.compare('/agent/unknown', {}, auth, 404)
        await self.compare('/agent/v1/execute', command, auth, 422)
        await self.compare('/agent/v1/execute', [], write, 422)
        result = await self.compare('/agent/v1/execute', command, write, 200)
        await self.compare('/agent/v1/execute', command, write, 200)
        await self.compare('/agent/v1/execute', {'command': 'chat', 'payload': {'name': 'Changed'}}, write, 409)
        self.assertTrue(result['created'])
        query = {'command': 'entity-version', 'payload': {'entity': 'chat', 'id': result['chat_id']}}
        version = (await self.compare('/agent/v1/query', query, auth, 200))['version']
        update = {'command': 'recipient', 'payload': {'chat_id': result['chat_id'], 'enabled': True, 'expected_version': version}}
        await self.compare('/agent/v1/execute', update, {**auth, 'Idempotency-Key': 'http_parity_00002'}, 200)
        await self.compare('/agent/v1/execute', update, {**auth, 'Idempotency-Key': 'http_parity_00003'}, 409)
        bad = {'command': 'chat-platform', 'payload': {'chat_id': result['chat_id'], 'platform': 'bad', 'expected_version': version}}
        # Version conflict is checked before validation in both implementations.
        await self.compare('/agent/v1/execute', bad, {**auth, 'Idempotency-Key': 'http_parity_00004'}, 409)
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM chats WHERE name='HTTP parity'").fetchone()[0], 1)
        async with self.engine.connect() as conn:
            self.assertEqual((await conn.execute(text("SELECT count(*) FROM chats WHERE name='HTTP parity'"))).scalar_one(), 1)

    async def test_main_app_pg_mode_keeps_sessions_and_isolates_sqlite(self):
        from fastapi_search import create_app

        self.app = create_app(
            self.root, 18765, {'test-token': {'csrf': 'test-csrf', 'expires': time.time() + 60}},
            pg_sessions=self.sessions,
        )
        browser = {
            'host': '127.0.0.1:18765', 'origin': 'http://127.0.0.1:18765',
            'cookie': 'pg_chat_session=test-token', 'x-csrf-token': 'test-csrf',
        }
        async with self.app.router.lifespan_context(self.app):
            with patch('fastapi_search.core.connect', side_effect=AssertionError('unexpected SQLite access')):
                status, session = await self.asgi('/api/session', {}, browser, method='GET')
                self.assertEqual((status, session), (200, {'authenticated': True, 'csrf': 'test-csrf', 'mode': 'postgres-chats'}))
                status, session = await self.asgi('/api/session', {},
                                                  {**browser, 'cookie': 'session=test-token'}, method='GET')
                self.assertEqual((status, session), (200, {'authenticated': False, 'csrf': None, 'mode': 'postgres-chats'}))
                for url, asset in (('/', 'index.html'), ('/style.css', 'style.css'), ('/app.js', 'app.js')):
                    with self.subTest(asset=asset):
                        headers = {}
                        status, body = await self.asgi(url, {}, browser, method='GET',
                                                       response_headers=headers, raw=True)
                        self.assertEqual(status, 200)
                        self.assertEqual(body, (Path(web.STATIC) / asset).read_bytes())
                        self.assertIn("default-src 'self'", headers['content-security-policy'])
                status, _ = await self.asgi('/', {}, {**browser, 'host': 'wrong'}, method='GET')
                self.assertEqual(status, 403)
                for method, path in (
                    ('GET', '/api/chats'), ('GET', '/api/tasks'), ('GET', '/api/search'),
                    ('GET', '/api/documents/1'), ('GET', '/public/documents/token'),
                    ('POST', '/api/blocks'), ('POST', '/api/offers/create'),
                ):
                    with self.subTest(path=path):
                        status, _ = await self.asgi(path, {}, browser, method=method)
                        self.assertEqual(status, 404)
                status, response = await self.asgi('/agent/v1/execute', {
                    'command': 'chat', 'payload': {'name': 'Main ASGI', 'platform': 'telegram'},
                }, {'authorization': 'Bearer ' + KEY, 'idempotency-key': 'main_asgi_chat_001'})
                self.assertEqual(status, 200)
                self.assertTrue(response['created'])
                headers = {}
                status, _ = await self.asgi('/api/logout', {}, browser, response_headers=headers)
                self.assertEqual(status, 200)
                self.assertTrue(headers['set-cookie'].startswith('pg_chat_session=;'))
                self.assertIn('Max-Age=0', headers['set-cookie'])
                status, session = await self.asgi('/api/session', {}, browser, method='GET')
                self.assertEqual((status, session), (200, {'authenticated': False, 'csrf': None, 'mode': 'postgres-chats'}))
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM chats WHERE name='Main ASGI'").fetchone()[0], 0)

    async def test_chat_directory_matches_legacy_after_agent_updates(self):
        from fastapi_search import create_app

        password = 'synthetic local test password'
        salt = b'test salt'
        (self.root / 'local-auth.json').write_text(json.dumps({
            'salt': salt.hex(), 'hash': web.password_hash(password, salt),
        }))
        self.app = create_app(self.root, 18765, pg_sessions=self.sessions)
        browser = {'host': '127.0.0.1:18765', 'origin': 'http://127.0.0.1:18765'}
        path = '/api/chat-directory'
        auth = {'Authorization': 'Bearer ' + KEY}
        response_headers = {}

        async with self.app.router.lifespan_context(self.app):
            status, _ = await self.asgi(path, {}, browser, method='GET')
            self.assertEqual(status, 401)
            status, logged_in = await self.asgi('/api/login', {'password': password}, browser,
                                                response_headers=response_headers)
            self.assertEqual(status, 200)
            self.assertEqual(logged_in['mode'], 'postgres-chats')
            self.assertTrue(response_headers['set-cookie'].startswith('pg_chat_session='))
            browser['cookie'] = response_headers['set-cookie'].split(';', 1)[0]
            status, _ = await self.asgi(path, {}, {**browser, 'host': 'wrong'}, method='GET')
            self.assertEqual(status, 403)

            for n, name in enumerate(('Бета', 'zeta', 'Zeta', 'Альфа')):
                created = await self.compare('/agent/v1/execute', {
                    'command': 'chat', 'payload': {'name': name, 'platform': 'telegram' if n else None},
                }, {**auth, 'Idempotency-Key': f'directory_chat_{n:05d}'}, 200)
                if n == 0:
                    hidden_chat_id = created['chat_id']
                if n == 1:
                    chat_id = created['chat_id']
            result = await self.compare('/agent/v1/query', {
                'command': 'entity-version', 'payload': {'entity': 'chat', 'id': chat_id},
            }, auth, 200)
            await self.compare('/agent/v1/execute', {'command': 'recipient', 'payload': {
                'chat_id': chat_id, 'expected_version': result['version'], 'enabled': True,
            }}, {**auth, 'Idempotency-Key': 'directory_role_00001'}, 200)

            with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
                db.execute("INSERT INTO history(entity,entity_id,action,data,at) VALUES ('chat',?,'visibility',?,?)",
                           (hidden_chat_id, json.dumps({'hidden': True}), fixture.DAY))
                db.commit()
            async with self.engine.begin() as conn:
                await conn.execute(text(
                    "INSERT INTO history(entity,entity_id,action,data,at) VALUES ('chat',:id,'visibility',:data,:at)"
                ), {'id': hidden_chat_id, 'data': json.dumps({'hidden': True}), 'at': fixture.DAY})

            legacy_token = uuid4().hex
            web.SESSIONS[legacy_token] = {'expires': time.time() + 60, 'csrf': 'legacy'}
            self.addCleanup(web.SESSIONS.pop, legacy_token, None)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('GET', f'/api/chats?date={fixture.DAY}', headers={'Cookie': f'session={legacy_token}'})
                old = conn.getresponse()
                self.assertEqual(old.status, 200)
                expected = json.loads(old.read())['chats']
            for entry in expected:
                del entry['counts']

            with patch('fastapi_search.core.connect', side_effect=AssertionError('unexpected SQLite access')):
                status, listed = await self.asgi(path, {}, browser, method='GET')
            self.assertEqual(status, 200)
            self.assertEqual(listed, {'chats': expected})
            self.assertEqual([item['name'] for item in listed['chats']], ['Zeta', 'zeta', 'Альфа', 'Бета'])
            self.assertTrue(listed['chats'][1]['recipient'])
            self.assertTrue(listed['chats'][-1]['hidden'])

            from sqlalchemy.exc import SQLAlchemyError
            with patch('platform_pg_chats.directory', side_effect=SQLAlchemyError('private details')):
                status, result = await self.asgi(path, {}, browser, method='GET')
            self.assertEqual((status, result), (500, {'error': 'Внутренняя ошибка API'}))

            async with self.engine.begin() as conn:
                await conn.execute(text('UPDATE platform_schema_version SET version=99'))
            status, _ = await self.asgi(path, {}, browser, method='GET')
            self.assertEqual(status, 503)

    async def test_browser_recipient_and_agent_share_chat_versions(self):
        from fastapi_search import create_app
        from sqlalchemy.exc import SQLAlchemyError

        token, csrf = uuid4().hex, 'csrf-test'
        sessions = {token: {'expires': time.time() + 60, 'csrf': csrf}}
        self.app = create_app(self.root, 18765, dict(sessions), pg_sessions=self.sessions)
        web.SESSIONS.update(sessions)
        self.addCleanup(web.SESSIONS.pop, token, None)
        browser = {
            'host': '127.0.0.1:18765', 'origin': 'http://127.0.0.1:18765',
            'cookie': f'pg_chat_session={token}', 'x-csrf-token': csrf,
        }
        auth = {'Authorization': 'Bearer ' + KEY}
        created = await self.compare('/agent/v1/execute', {
            'command': 'chat', 'payload': {'name': 'Recipient parity'},
        }, {**auth, 'Idempotency-Key': 'browser_recipient_001'}, 200)
        chat_id = created['chat_id']
        query = {'command': 'entity-version', 'payload': {'entity': 'chat', 'id': chat_id}}
        before = await self.compare('/agent/v1/query', query, auth, 200)
        path = '/api/recipient'
        data = {'chat_id': chat_id, 'enabled': True}
        for headers, expected in (
            ({**browser, 'host': 'wrong'}, 403),
            ({**browser, 'origin': 'http://wrong'}, 403),
            ({**browser, 'cookie': ''}, 401),
            ({**browser, 'x-csrf-token': ''}, 403),
        ):
            with self.subTest(headers=headers):
                status, _ = await self.asgi(path, data, headers)
                self.assertEqual(status, expected)

        legacy_port = self.server.server_port
        legacy_headers = {
            'Origin': f'http://127.0.0.1:{legacy_port}', 'Cookie': f'session={token}',
            'X-CSRF-Token': csrf, 'Content-Type': 'application/json',
        }
        for payload, expected in (({**data, 'enabled': 'yes'}, 409), (data, 200)):
            with closing(http.client.HTTPConnection('127.0.0.1', legacy_port, timeout=10)) as conn:
                conn.request('POST', path, json.dumps(payload), legacy_headers)
                old = conn.getresponse()
                self.assertEqual(old.status, expected)
                old_data = json.loads(old.read())
            with patch('fastapi_search.core.connect', side_effect=AssertionError('unexpected SQLite access')):
                self.assertEqual(await self.asgi(path, payload, browser), (expected, old_data))

        after = await self.compare('/agent/v1/query', query, auth, 200)
        self.assertNotEqual(before['version'], after['version'])
        await self.compare('/agent/v1/execute', {'command': 'recipient', 'payload': {
            'chat_id': chat_id, 'enabled': False, 'expected_version': before['version'],
        }}, {**auth, 'Idempotency-Key': 'browser_recipient_002'}, 409)

        # Fail after the row update and confirm that rollback keeps the shared state.
        with patch('platform_pg_chats._history', side_effect=SQLAlchemyError('private details')):
            result = await self.asgi(path, {**data, 'enabled': False}, browser)
        self.assertEqual(result, (500, {'error': 'Внутренняя ошибка API'}))
        self.assertEqual(await self.compare('/agent/v1/query', query, auth, 200), after)
        status, listed = await self.asgi('/api/chat-directory', {}, browser, method='GET')
        self.assertEqual(status, 200)
        self.assertTrue(listed['chats'][0]['recipient'])
        async with self.engine.begin() as conn:
            await conn.execute(text('UPDATE platform_schema_version SET version=99'))
        status, _ = await self.asgi(path, {**data, 'enabled': False}, browser)
        self.assertEqual(status, 503)

    async def test_browser_chat_platform_preserves_legacy_history_and_conflicts(self):
        from fastapi_search import create_app

        token, csrf = uuid4().hex, 'csrf-test'
        sessions = {token: {'expires': time.time() + 60, 'csrf': csrf}}
        self.app = create_app(self.root, 18765, dict(sessions), pg_sessions=self.sessions)
        web.SESSIONS.update(sessions)
        self.addCleanup(web.SESSIONS.pop, token, None)
        browser = {
            'host': '127.0.0.1:18765', 'origin': 'http://127.0.0.1:18765',
            'cookie': f'pg_chat_session={token}', 'x-csrf-token': csrf,
        }
        auth = {'Authorization': 'Bearer ' + KEY}
        created = await self.compare('/agent/v1/execute', {
            'command': 'chat', 'payload': {'name': 'Platform parity'},
        }, {**auth, 'Idempotency-Key': 'browser_platform_001'}, 200)
        chat_id = created['chat_id']
        query = {'command': 'entity-version', 'payload': {'entity': 'chat', 'id': chat_id}}
        before = await self.compare('/agent/v1/query', query, auth, 200)
        path = '/api/chat-platform'
        data = {'chat_id': chat_id, 'platform': 'whatsapp', 'reason': 'Проверка источника'}
        self.assertEqual((await self.asgi(path, data, {**browser, 'x-csrf-token': ''}))[0], 403)

        legacy_port = self.server.server_port
        legacy_headers = {
            'Origin': f'http://127.0.0.1:{legacy_port}', 'Cookie': f'session={token}',
            'X-CSRF-Token': csrf, 'Content-Type': 'application/json',
        }
        for payload, expected in (
            ({**data, 'platform': 'other'}, 409),
            (data, 200),
            ({**data, 'reason': 'Повтор без изменения'}, 200),
        ):
            with closing(http.client.HTTPConnection('127.0.0.1', legacy_port, timeout=10)) as conn:
                conn.request('POST', path, json.dumps(payload), legacy_headers)
                old = conn.getresponse()
                self.assertEqual(old.status, expected)
                old_data = json.loads(old.read())
            with patch('fastapi_search.core.connect', side_effect=AssertionError('unexpected SQLite access')):
                self.assertEqual(await self.asgi(path, payload, browser), (expected, old_data))

        after = await self.compare('/agent/v1/query', query, auth, 200)
        self.assertNotEqual(before['version'], after['version'])
        await self.compare('/agent/v1/execute', {'command': 'chat-platform', 'payload': {
            'chat_id': chat_id, 'platform': 'telegram', 'expected_version': before['version'],
        }}, {**auth, 'Idempotency-Key': 'browser_platform_002'}, 409)
        status, listed = await self.asgi('/api/chat-directory', {}, browser, method='GET')
        self.assertEqual(status, 200)
        self.assertEqual(listed['chats'][0]['platform'], 'whatsapp')
        async with self.engine.connect() as conn:
            records = (await conn.execute(text(
                "SELECT data FROM history WHERE entity='chat' AND entity_id=:id AND action='platform'"
            ), {'id': chat_id})).scalars().all()
        self.assertEqual([json.loads(record) for record in records], [
            {'platform': 'whatsapp', 'previous': None, 'reason': data['reason']},
        ])

    async def test_browser_create_chat_keeps_legacy_duplicate_semantics(self):
        from fastapi_search import create_app

        token, csrf = uuid4().hex, 'csrf-test'
        sessions = {token: {'expires': time.time() + 60, 'csrf': csrf}}
        self.app = create_app(self.root, 18765, dict(sessions), pg_sessions=self.sessions)
        web.SESSIONS.update(sessions)
        self.addCleanup(web.SESSIONS.pop, token, None)
        browser = {
            'host': '127.0.0.1:18765', 'origin': 'http://127.0.0.1:18765',
            'cookie': f'pg_chat_session={token}', 'x-csrf-token': csrf,
        }
        legacy_port = self.server.server_port
        legacy_headers = {
            'Origin': f'http://127.0.0.1:{legacy_port}', 'Cookie': f'session={token}',
            'X-CSRF-Token': csrf, 'Content-Type': 'application/json',
        }
        path = '/api/chat'
        data = {'name': '  Browser creation  ', 'platform': 'telegram'}
        for payload, expected_status, expected_result in (
            (data, 200, {'chat_id': 1, 'created': True, 'platform': 'telegram', 'hidden': False}),
            ({**data, 'platform': 'whatsapp'}, 200, {'chat_id': 1, 'created': False, 'hidden': False}),
            ({**data, 'platform': 'bad'}, 200, {'chat_id': 1, 'created': False, 'hidden': False}),
            ({'name': 'Invalid platform', 'platform': 'bad'}, 409,
             {'error': 'Укажите Telegram или WhatsApp для схемы v2'}),
        ):
            with closing(http.client.HTTPConnection('127.0.0.1', legacy_port, timeout=10)) as conn:
                conn.request('POST', path, json.dumps(payload), legacy_headers)
                old = conn.getresponse()
                self.assertEqual(old.status, expected_status)
                self.assertEqual(json.loads(old.read()), expected_result)
            with patch('fastapi_search.core.connect', side_effect=AssertionError('unexpected SQLite access')):
                self.assertEqual(await self.asgi(path, payload, browser), (expected_status, expected_result))

        auth = {'Authorization': 'Bearer ' + KEY}
        version = await self.compare('/agent/v1/query', {
            'command': 'entity-version', 'payload': {'entity': 'chat', 'id': 1},
        }, auth, 200)
        self.assertTrue(version['version'])
        result = await self.compare('/agent/v1/execute', {
            'command': 'chat', 'payload': {'name': 'Browser creation'},
        }, {**auth, 'Idempotency-Key': 'browser_create_001'}, 200)
        self.assertEqual(result, {'chat_id': 1, 'created': False, 'platform': 'telegram', 'hidden': False})
        async with self.engine.connect() as conn:
            self.assertEqual((await conn.execute(text('SELECT count(*) FROM chats'))).scalar_one(), 1)
            actions = (await conn.execute(text('SELECT action FROM history ORDER BY id'))).scalars().all()
        self.assertEqual(actions, ['create', 'platform'])

        racing_data = {'name': 'Concurrent creation', 'platform': 'whatsapp'}
        browser_result, agent_result = await asyncio.gather(
            self.asgi(path, racing_data, browser),
            self.asgi('/agent/v1/execute', {'command': 'chat', 'payload': racing_data}, {
                'authorization': 'Bearer ' + KEY, 'idempotency-key': 'browser_create_002',
            }),
        )
        self.assertEqual([browser_result[0], agent_result[0]], [200, 200])
        self.assertEqual(browser_result[1]['chat_id'], agent_result[1]['chat_id'])
        self.assertNotEqual(browser_result[1]['created'], agent_result[1]['created'])
        async with self.engine.connect() as conn:
            saved = (await conn.execute(text("SELECT count(*) FROM chats WHERE name='Concurrent creation'"))).scalar_one()
        self.assertEqual(saved, 1)

    async def test_browser_chat_visibility_and_hidden_duplicate_match_sqlite(self):
        from fastapi_search import create_app

        token, csrf = uuid4().hex, 'csrf-test'
        sessions = {token: {'expires': time.time() + 60, 'csrf': csrf}}
        self.app = create_app(self.root, 18765, dict(sessions), pg_sessions=self.sessions)
        web.SESSIONS.update(sessions)
        self.addCleanup(web.SESSIONS.pop, token, None)
        browser = {
            'host': '127.0.0.1:18765', 'origin': 'http://127.0.0.1:18765',
            'cookie': f'pg_chat_session={token}', 'x-csrf-token': csrf,
        }
        auth = {'Authorization': 'Bearer ' + KEY}
        created = await self.compare('/agent/v1/execute', {
            'command': 'chat', 'payload': {'name': 'Visibility parity', 'platform': 'telegram'},
        }, {**auth, 'Idempotency-Key': 'browser_visibility_001'}, 200)
        chat_id = created['chat_id']
        legacy_port = self.server.server_port
        legacy_headers = {
            'Origin': f'http://127.0.0.1:{legacy_port}', 'Cookie': f'session={token}',
            'X-CSRF-Token': csrf, 'Content-Type': 'application/json',
        }
        path = '/api/chat-visibility'
        data = {'chat_id': chat_id, 'hidden': True, 'reason': 'Выведен из работы'}
        self.assertEqual((await self.asgi(path, data, {**browser, 'x-csrf-token': ''}))[0], 403)

        async def compare_browser(target, payload, expected_status, expected_result):
            with closing(http.client.HTTPConnection('127.0.0.1', legacy_port, timeout=10)) as conn:
                conn.request('POST', target, json.dumps(payload), legacy_headers)
                old = conn.getresponse()
                self.assertEqual((old.status, json.loads(old.read())), (expected_status, expected_result))
            with patch('fastapi_search.core.connect', side_effect=AssertionError('unexpected SQLite access')):
                self.assertEqual(await self.asgi(target, payload, browser), (expected_status, expected_result))

        async def assert_hidden(hidden):
            status, listed = await self.asgi('/api/chat-directory', {}, browser, method='GET')
            self.assertEqual(status, 200)
            self.assertEqual(listed['chats'][0]['hidden'], hidden)
            self.assertEqual(listed['chats'][0]['platform'], 'telegram')

        await compare_browser(path, {**data, 'hidden': 1}, 409, {'error': 'hidden must be boolean'})
        await compare_browser(path, data, 200, {'chat_id': chat_id, 'hidden': True})
        await compare_browser(path, {**data, 'reason': 'Повтор'}, 200, {'chat_id': chat_id, 'hidden': True})
        await compare_browser('/api/chat', {'name': 'Visibility parity', 'platform': 'whatsapp'}, 200,
                              {'chat_id': chat_id, 'created': False, 'hidden': True})
        await assert_hidden(True)
        await compare_browser(path, {'chat_id': chat_id, 'hidden': False}, 200, {'chat_id': chat_id, 'hidden': False})
        await assert_hidden(False)
        async with self.engine.connect() as conn:
            records = (await conn.execute(text(
                "SELECT data FROM history WHERE entity='chat' AND entity_id=:id AND action='visibility' ORDER BY id"
            ), {'id': chat_id})).scalars().all()
        self.assertEqual([json.loads(record) for record in records], [
            {'hidden': True, 'reason': data['reason']},
            {'hidden': False, 'reason': 'Решение пользователя'},
        ])

    async def test_pg_cli_does_not_open_sqlite_and_disposes_engine(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from fastapi_search import main

        (self.root / 'local-auth.json').touch()
        args = ['fastapi_search.py', '--root', str(self.root), '--postgres-chats', '--port', '18766']
        owned = SimpleNamespace(dispose=AsyncMock(wraps=self.engine.dispose))
        with patch('sys.argv', args), \
             patch('platform_database.database_url', return_value='test-url'), \
             patch('platform_database.create_database', return_value=(owned, self.sessions)) as database, \
             patch('fastapi_search.core.connect', side_effect=AssertionError('unexpected SQLite access')), \
             patch('uvicorn.run') as run:
            main()
        database.assert_called_once_with('test-url')
        run.assert_called_once()
        app = run.call_args.args[0]
        self.assertEqual(run.call_args.kwargs['host'], '127.0.0.1')
        self.assertEqual(run.call_args.kwargs['port'], 18766)
        async with app.router.lifespan_context(app):
            owned.dispose.assert_not_awaited()
        owned.dispose.assert_awaited_once()

    async def test_migration_idempotency_and_future_version_refusal(self):
        await self.migration.migrate(self.engine)
        async with self.sessions() as session:
            await self.migration.check_schema(session)
        async with self.engine.begin() as conn:
            await conn.execute(text('UPDATE platform_schema_version SET version=:version'), {'version': self.migration.VERSION + 1})
        with self.assertRaises(self.migration.SchemaError):
            await self.migration.migrate(self.engine)
        auth = {'authorization': 'Bearer ' + KEY, 'idempotency-key': 'future_schema_00001'}
        status, _ = await self.asgi('/agent/v1/execute', {'command': 'chat', 'payload': {'name': 'Blocked'}}, auth)
        self.assertEqual(status, 503)
        async with self.engine.connect() as conn:
            self.assertEqual((await conn.execute(text('SELECT count(*) FROM chats'))).scalar_one(), 0)

    async def test_company_schema_matches_sqlite_and_has_partial_unique_index(self):
        from sqlalchemy.exc import IntegrityError

        records = (
            ('Candidate A', '7707083893', 'unverified'),
            ('Candidate B', '7707083893', 'conflict'),
            ('Verified company', '7707083893', 'verified'),
            ('Unknown', None, 'missing'),
        )
        insert = 'INSERT INTO companies(name, inn, inn_status) VALUES'
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.executemany(insert + ' (?,?,?)', records)
            sqlite_rows = db.execute('SELECT id,name,inn,inn_status FROM companies ORDER BY id').fetchall()
            for invalid in (('Duplicate', '7707083893', 'verified'), ('Bad status', None, 'unknown')):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(insert + ' (?,?,?)', invalid)
        query = text(insert + ' (:name,:inn,:status)')
        async with self.engine.begin() as conn:
            for name, inn, status in records:
                await conn.execute(query, {'name': name, 'inn': inn, 'status': status})
            pg_rows = (await conn.execute(text('SELECT id,name,inn,inn_status FROM companies ORDER BY id'))).all()
            self.assertEqual([tuple(row) for row in pg_rows], sqlite_rows)
        for name, inn, status in (('Duplicate', '7707083893', 'verified'), ('Bad status', None, 'unknown')):
            with self.assertRaises(IntegrityError):
                async with self.engine.begin() as conn:
                    await conn.execute(query, {'name': name, 'inn': inn, 'status': status})

    async def test_pg_company_directory_matches_sqlite_query_contract(self):
        from fastapi_search import create_app

        token = uuid4().hex
        sessions = {token: {'expires': time.time() + 60, 'csrf': 'csrf-test'}}
        self.app = create_app(self.root, 18765, dict(sessions), pg_sessions=self.sessions)
        web.SESSIONS.update(sessions)
        self.addCleanup(web.SESSIONS.pop, token, None)
        browser = {'host': '127.0.0.1:18765', 'cookie': f'pg_chat_session={token}'}
        path = '/api/companies'
        rows = [
            {'name': 'Straße', 'inn': None, 'status': 'missing'},
            {'name': 'ЁЛКА %_+', 'inn': '7707083893', 'status': 'verified'},
            {'name': 'ЁЛКА %_+', 'inn': '7707083893', 'status': 'unverified'},
            {'name': 'бета', 'inn': '4330180935', 'status': 'conflict'},
            *({'name': f'z Limited {number:03}', 'inn': None, 'status': 'missing'} for number in range(110)),
        ]
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.executemany('INSERT INTO companies(name,inn,inn_status) VALUES (:name,:inn,:status)', rows)
            db.commit()
        async with self.engine.begin() as conn:
            await conn.execute(text('INSERT INTO companies(name,inn,inn_status) VALUES (:name,:inn,:status)'), rows)

        async with self.app.router.lifespan_context(self.app):
            self.assertEqual((await self.asgi(path, {}, {**browser, 'host': 'wrong'}, method='GET'))[0], 403)
            self.assertEqual((await self.asgi(path, {}, {**browser, 'cookie': ''}, method='GET'))[0], 401)
            for query, expected_status, count in (
                ([], 200, 100),
                ([('q', '')], 200, 100),
                ([('q', ' 	 ')], 200, 100),
                ([('q', 'LIMITED')], 200, 100),
                ([('q', '  STRASSE  ')], 200, 1),
                ([('q', 'ёлка %_+')], 200, 2),
                ([('q', '770708')], 200, 2),
                ([('q', ''), ('q', 'бЕтА'), ('q', 'strasse')], 200, 1),
                ([('q', 'x' * 500)], 200, 0),
                ([('q', 'x' * 501)], 409, None),
            ):
                with self.subTest(query=query):
                    target = path + '?' + urlencode(query)
                    with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                        conn.request('GET', target, headers={'Cookie': f'session={token}'})
                        old = conn.getresponse()
                        self.assertEqual(old.status, expected_status)
                        expected = json.loads(old.read())
                    with patch('fastapi_search.core.connect', side_effect=AssertionError('unexpected SQLite access')):
                        self.assertEqual(await self.asgi(target, {}, browser, method='GET'), (expected_status, expected))
                    if expected_status == 200:
                        self.assertEqual(len(expected['companies']), count)

            async with self.engine.begin() as conn:
                await conn.execute(text('UPDATE platform_schema_version SET version=99'))
            self.assertEqual((await self.asgi(path, {}, browser, method='GET'))[0], 503)

    async def test_pg_sources_matches_sqlite_browser_and_agent_contract(self):
        from fastapi_search import create_app

        token = uuid4().hex
        sessions = {token: {'expires': time.time() + 60, 'csrf': 'csrf-test'}}
        self.app = create_app(self.root, 18765, dict(sessions), pg_sessions=self.sessions)
        web.SESSIONS.update(sessions)
        self.addCleanup(web.SESSIONS.pop, token, None)
        browser = {'host': '127.0.0.1:18765', 'cookie': f'pg_chat_session={token}'}
        day = '2026-11-19'
        previous = '2026-11-18'
        capability_name = 'https://test.invalid/public/documents/' + 'x' * 30
        chats = [('Ящик', 1), ('Alpha', 0), ('alpha', 0), ('Beta', 0),
                 ('Zed', 0), ('Empty', 1), (capability_name, 0), ('Inactive', 0)]
        records = [
            ('INSERT INTO chats(name,recipient) VALUES (:name,:recipient)',
             [{'name': name, 'recipient': role} for name, role in chats]),
            ("INSERT INTO companies(name,inn_status) VALUES ('Source supplier','missing')", [{}]),
            ("""INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (:chat,:day,1,'Input',:path,'hash',:day)""",
             [{'chat': identifier, 'day': previous if identifier == 5 else day, 'path': f'input-{identifier}.txt'}
              for identifier in (1, 2, 3, 4, 5, 7, 8)]),
            ('INSERT INTO offers(company_id,message_id) VALUES (1,:message)',
             [{'message': identifier} for identifier in range(1, 8)]),
            ("INSERT INTO terms(offer_id,data,active) VALUES (:offer,'{}',:active)",
             [{'offer': offer, 'active': active} for offer, active in (
                 (1,1), (1,0), (1,1), (2,1), (3,1), (4,1), (5,1), (6,1), (7,0),
             )]),
            ("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('chat',:chat,:action,:data,'2026-11-19')""",
             [{'chat': chat, 'action': action, 'data': json.dumps(data)} for chat, action, data in (
                 (1, 'platform', {'platform': 'whatsapp'}),
                 (3, 'visibility', {'hidden': False}),
                 (3, 'visibility', {'hidden': 'manual-hold'}),
                 (4, 'visibility', {'hidden': True}),
                 (4, 'visibility', {'hidden': False}),
                 (1, 'platform', {'platform': 'telegram'}),
                 (4, 'platform', {'platform': 'whatsapp'}),
                 (1, 'recipient', {'enabled': True}),
             )]),
        ]
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement, rows in records:
                db.executemany(statement, rows)
            db.commit()
        async with self.engine.begin() as conn:
            for statement, rows in records:
                await conn.execute(text(statement), rows)

        async with self.app.router.lifespan_context(self.app):
            path = '/api/sources'
            expected_day = {'sources': [
                {'id': 2, 'name': 'Alpha', 'platform': None, 'count': 1},
                {'id': 4, 'name': 'Beta', 'platform': 'whatsapp', 'count': 1},
                {'id': 7, 'name': capability_name, 'platform': None, 'count': 1},
                {'id': 1, 'name': 'Ящик', 'platform': 'telegram', 'count': 2},
            ]}
            for query, status, expected in (
                ([('date', day)], 200, expected_day),
                ([('date', previous)], 200, {'sources': [{'id': 5, 'name': 'Zed', 'platform': None, 'count': 1}]}),
                ([('date', ''), ('date', day), ('date', previous)], 200, expected_day),
                ([('date', '2026-11-17')], 200, {'sources': []}),
                ([], 409, {'error': 'date must be YYYY-MM-DD'}),
                ([('date', '2026-02-29')], 409, {'error': 'date must be YYYY-MM-DD'}),
            ):
                with self.subTest(query=query):
                    target = path + '?' + urlencode(query)
                    with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                        conn.request('GET', target, headers={'Cookie': f'session={token}'})
                        legacy = conn.getresponse()
                        self.assertEqual((legacy.status, json.loads(legacy.read())), (status, expected))
                    with patch('fastapi_search.core.connect', side_effect=AssertionError('unexpected SQLite access')):
                        self.assertEqual(await self.asgi(target, {}, browser, method='GET'), (status, expected))
            self.assertEqual((await self.asgi(path, {}, {**browser, 'host': 'wrong'}, method='GET'))[0], 403)
            self.assertEqual((await self.asgi(path, {}, {**browser, 'cookie': ''}, method='GET'))[0], 401)

            auth = {'Authorization': 'Bearer ' + KEY}
            for payload, status in (({'date': day}, 200), ({'date': '2026-11-17'}, 200),
                                    ({}, 422), ({'date': 'bad'}, 422), ({'date': day, 'extra': True}, 422)):
                result = await self.compare('/agent/v1/query', {'command': 'sources', 'payload': payload}, auth, status)
                if payload == {'date': day}:
                    self.assertEqual(result['sources'][2]['name'], 'https://test.invalid/public/documents/[скрыто]')
            self.assertEqual((await self.asgi('/agent/v1/query', {'command': 'sources', 'payload': {'date': day}}, {}))[0], 401)
            async with self.engine.begin() as conn:
                for table, count in (('offers', 7), ('terms', 9), ('history', 8), ('operations', 0)):
                    self.assertEqual(await conn.scalar(text(f'SELECT count(*) FROM {table}')), count)
                await conn.execute(text('UPDATE platform_schema_version SET version=99'))
            self.assertEqual((await self.asgi(path + '?date=' + day, {}, browser, method='GET'))[0], 503)
            self.assertEqual((await self.asgi('/agent/v1/query', {'command': 'sources', 'payload': {'date': day}},
                                             {'authorization': 'Bearer ' + KEY}))[0], 503)

    async def test_message_attachment_matches_sqlite_limits_and_integrity(self):
        from fastapi_search import create_app

        source_root = self.root.parent / 'pg-attachments'
        execute, query = '/agent/v1/execute', '/agent/v1/query'
        auth = {'Authorization': 'Bearer ' + KEY}

        def headers(key):
            return {**auth, 'Idempotency-Key': 'attachment_test_' + key}

        def attach(message_id, name, data):
            return {'command': 'ingest-attachment', 'payload': {'message_id': message_id, 'name': name, 'data': data}}

        def read(message_id):
            return {'command': 'source-read', 'payload': {'message_id': message_id}}

        def encode(data):
            return base64.b64encode(data).decode()

        await self.compare(query, read(1), auth, 422)
        rejected = attach(1, 'original.bin', encode(b'file'))
        actor = {'authorization': auth['Authorization'], 'idempotency-key': 'attach_disabled_1'}
        self.assertEqual((await self.asgi(execute, rejected, actor))[0], 422)
        self.app = create_app(self.root, 18765, pg_sessions=self.sessions, source_root=source_root)
        chat = await self.compare(execute, {'command': 'chat', 'payload': {'name': 'Attachment source'}},
                                  headers('attach_source_chat'), 200)
        for message_id in (1, 2):
            ingest = {'command': 'ingest', 'payload': {
                'chat_id': chat['chat_id'], 'date': '2026-11-19', 'text': f'Source {message_id}',
            }}
            creds = headers(f'attach_ingest_{message_id}')
            legacy, pg = self.legacy(execute, ingest, creds), await self.asgi(execute, ingest, {k.lower(): v for k, v in creds.items()})
            self.assertEqual((legacy[0], pg[0]), (200, 200), (legacy, pg))
            self.assertEqual((legacy[1]['message_id'], pg[1]['message_id']), (message_id, message_id))
        await self.compare(query, read(1), {}, 401)
        await self.compare(execute, rejected, {}, 401)
        self.assertEqual((await self.asgi(execute, rejected, {
            **actor, 'content-length': str(28 * 1024 * 1024 + 1),
        }))[0], 422)
        await self.compare(query, read(1), auth, 422)

        for index, (name, value) in enumerate((
            ('../invalid.txt', encode(b'file')), ('invalid' + chr(92) + 'name', encode(b'file')),
            ('original.bin', 'url-safe-encoding'), ('original.bin', ''), ('long.' + 'x' * 40, encode(b'file')),
        )):
            await self.compare(execute, attach(1, name, value), headers(f'attach_invalid_{index}'), 422)
        await self.compare(execute, attach(999, 'original.bin', encode(b'file')), headers('attach_absent_1'), 422)
        maximum = 10 * 1024 * 1024
        data = b'x' * maximum
        await self.compare(execute, attach(1, 'original.bin', encode(data + b'x')), headers('attach_oversize_1'), 422)
        # The attachment limit must not be inherited by ordinary write commands.
        oversized = {'command': 'chat', 'payload': {'name': 'x' * 1000000}}
        await self.compare(execute, oversized, headers('attach_command_cap'), 422)

        request = attach(1, 'оригинал.bin', encode(data))
        creds = headers('attach_source_001')
        result = await self.compare(execute, request, creds, 200)
        self.assertEqual(result, {'message_id': 1, 'name': 'оригинал.bin', 'sha256': trading.sha(data)})
        await self.compare(execute, request, creds, 200)
        await self.compare(execute, attach(1, 'different.bin', encode(b'file')), creds, 409)
        await self.compare(execute, request, headers('attach_source_second'), 422)
        returned = await self.compare(query, read(1), auth, 200)
        self.assertEqual(base64.b64decode(returned.pop('data')), data)
        self.assertEqual(returned, result)
        async with self.engine.connect() as conn:
            attachment = (await conn.execute(text("SELECT source_copy_path FROM messages WHERE id=1"))).scalar_one()
            history = (await conn.execute(text("SELECT data FROM history WHERE entity='message' AND entity_id=1 AND action='source_attachment'"))).scalar_one()
        self.assertEqual(json.loads(history), {'name': result['name'], 'path': attachment, 'sha256': result['sha256'], 'source': 'API агента'})
        with (source_root / attachment).open('r+b') as stream:
            stream.truncate(maximum + 1)
        self.assertEqual((await self.asgi(query, read(1), {'authorization': auth['Authorization']}))[0], 422)
        (source_root / attachment).write_bytes(b'tampered')
        self.assertEqual((await self.asgi(query, read(1), {'authorization': auth['Authorization']}))[0], 422)
        (source_root / attachment).unlink()
        self.assertEqual((await self.asgi(query, read(1), {'authorization': auth['Authorization']}))[0], 422)

    async def test_message_attachment_rolls_back_file_and_serializes_competing_writes(self):
        import platform_pg_api

        source_root = self.root.parent / 'pg-attachments'
        self.app = platform_pg_api.create_app(self.sessions, source_root=source_root)
        execute = '/agent/v1/execute'
        auth = {'authorization': 'Bearer ' + KEY}

        async def write(command, payload, key):
            return await self.asgi(execute, {'command': command, 'payload': payload}, {**auth, 'idempotency-key': key})

        code, chat = await write('chat', {'name': 'Attachment rollback chat'}, 'attach_rollback_chat')
        self.assertEqual(code, 200)
        code, message = await write('ingest', {'chat_id': chat['chat_id'], 'text': 'Source'}, 'attach_rollback_ingest')
        self.assertEqual(code, 200)
        first = {'message_id': message['message_id'], 'name': 'one.txt', 'data': base64.b64encode(b'one').decode()}
        second = {**first, 'name': 'two.txt', 'data': base64.b64encode(b'two').decode()}
        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE history ADD CONSTRAINT test_deny_attach CHECK (action <> 'source_attachment')"))
        self.assertEqual((await write('ingest-attachment', first, 'attach_rollback_first'))[0], 500)
        self.assertEqual([item for item in source_root.rglob('*') if item.is_file()], [source_root / message['path']])
        async with self.engine.begin() as conn:
            self.assertIsNone((await conn.execute(text('SELECT source_copy_path FROM messages'))).scalar_one())
            self.assertFalse((await conn.execute(text("SELECT 1 FROM operations WHERE key='agent:attach_rollback_first'"))).scalar())
            await conn.execute(text('ALTER TABLE history DROP CONSTRAINT test_deny_attach'))
        results = await asyncio.gather(
            write('ingest-attachment', first, 'attach_rollback_first'),
            write('ingest-attachment', second, 'attach_competing_2'),
        )
        self.assertEqual(sorted(status for status, _ in results), [200, 422])
        success = next(result for status, result in results if status == 200)
        query = {'command': 'source-read', 'payload': {'message_id': message['message_id']}}
        status, returned = await self.asgi('/agent/v1/query', query, auth)
        self.assertEqual(status, 200)
        expected = first if success['name'] == first['name'] else second
        self.assertEqual(returned['data'], expected['data'])
        self.assertEqual(len([item for item in source_root.rglob('*') if item.is_file()]), 2)
        async with self.engine.connect() as conn:
            self.assertEqual((await conn.execute(text("SELECT count(*) FROM history WHERE action='source_attachment'"))).scalar_one(), 1)

    async def test_ingest_matches_sqlite_and_preserves_versions(self):
        import platform_pg_api

        source_root = self.root.parent / 'pg-ingest'
        self.app = platform_pg_api.create_app(self.sessions, source_root=source_root)
        auth = {'Authorization': 'Bearer ' + KEY}
        path = '/agent/v1/execute'
        for index in (1, 2):
            await self.compare(path, {'command': 'chat', 'payload': {'name': f'Ingest chat {index}'}},
                               {**auth, 'Idempotency-Key': f'ingest_chat_{index:05d}'}, 200)

        base = {'chat_id': 1, 'date': '2026-11-19', 'time': '14:20', 'author': 'Автор',
                'text': 'Исходное сообщение', 'source_heading': 'Заголовок', 'source_id': 'Msg_001'}
        for index, (payload, expected_version, expected_warnings) in enumerate((
            (base, 1, []),
            ({**base, 'source_heading': {'ignored on duplicate': True}}, None, []),
            ({**base, 'text': 'Редакция'}, 2, []),
            (base, 3, []),
            ({**base, 'source_id': None}, 1, ['possible_duplicate']),
            ({**base, 'chat_id': 2}, 1, []),
        )):
            request = {'command': 'ingest', 'payload': payload}
            legacy_headers = {**auth, 'Idempotency-Key': f'ingest_legacy_{index:05d}'}
            pg_headers = {key.lower(): value for key, value in legacy_headers.items()}
            old_status, old = self.legacy(path, request, legacy_headers)
            status, new = await self.asgi(path, request, pg_headers)
            self.assertEqual((old_status, status), (200, 200))
            self.assertEqual(await self.asgi(path, request, pg_headers), (200, new))
            replay = {**request, 'payload': {**payload, 'author': 'Изменение'}}
            self.assertEqual((await self.asgi(path, replay, pg_headers))[0], 409)
            if expected_version is None:
                self.assertEqual(old, new)
                self.assertEqual(new, {'message_id': 1, 'duplicate': True})
                continue
            old_file = self.root / old.pop('path')
            pg_file = source_root / new.pop('path')
            self.assertEqual(old, new)
            self.assertEqual(new['version'], expected_version)
            self.assertEqual(new['warnings'], expected_warnings)
            self.assertEqual(pg_file.parent.relative_to(source_root), old_file.parent.relative_to(self.root))
            self.assertEqual(pg_file.read_bytes(), payload['text'].encode())
            self.assertEqual(pg_file.read_bytes(), old_file.read_bytes())

        for invalid in ({'source_file': None}, {'reply_block_id': 1}, {'date': '../x'},
                        {'source_id': ''}, {'text': ''}, {'time': {}}, {'chat_id': True}):
            request = {'command': 'ingest', 'payload': {**base, 'source_id': None, **invalid}}
            self.assertEqual((await self.asgi(path, request, {
                'authorization': 'Bearer ' + KEY, 'idempotency-key': 'ingest_invalid_00001',
            }))[0], 422)

        async with self.engine.connect() as conn:
            events = (await conn.execute(text("""
                SELECT entity_id,data FROM history WHERE entity='message' AND action='ingest' ORDER BY id
            """))).all()
            self.assertEqual([name for name, _ in events], [1, 2, 3, 4, 5])
            self.assertEqual([json.loads(value)['version'] for _, value in events], [1, 2, 3, 1, 1])
            self.assertEqual(len(list(source_root.rglob('*.txt'))), 5)

    async def test_ingest_reply_matches_sqlite_and_preserves_deduplication(self):
        import platform_pg_api

        source_root = self.root.parent / 'pg-replies'
        execute = '/agent/v1/execute'
        auth = {'Authorization': 'Bearer ' + KEY}

        def headers(key):
            return {**auth, 'Idempotency-Key': key}

        def pg_headers(key):
            return {k.lower(): v for k, v in headers(key).items()}

        def ingest(**changes):
            return {'command': 'ingest', 'payload': {
                'chat_id': 1, 'date': '2026-11-19', 'text': 'Reply text',
                'source_id': 'source-reply', 'reply_block_id': 1, **changes,
            }}

        request = ingest()
        self.assertEqual((await self.asgi(execute, request, pg_headers('ingest_reply_disabled')))[0], 422)
        self.assertFalse(source_root.exists())
        self.app = platform_pg_api.create_app(self.sessions, source_root=source_root)
        for index in (1, 2):
            await self.compare(execute, {'command': 'chat', 'payload': {'name': f'Reply chat {index}'}},
                               headers(f'ingest_reply_chat_{index}'), 200)
        block = """
            INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
            VALUES (1,'2026-11-19','[]','[]','{}','hash1','Block 1','2026-11-19'),
                   (2,'2026-11-19','[]','[]','{}','hash2','Block 2','2026-11-19')
        """
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute(block)
            db.commit()
        async with self.engine.begin() as conn:
            await conn.execute(text(block))

        for index, reply in enumerate((2, 99, 0, True, '1', 1.5, 2**63, -(2**63)-1)):
            await self.compare(execute, ingest(reply_block_id=reply), headers(f'ingest_rejected_reply_{index}'), 422)
        self.assertFalse(source_root.exists())

        old_status, old = self.legacy(execute, request, headers('ingest_valid_reply'))
        status, new = await self.asgi(execute, request, pg_headers('ingest_valid_reply'))
        self.assertEqual((old_status, status), (200, 200), (old, new))
        self.assertEqual(await self.asgi(execute, request, pg_headers('ingest_valid_reply')), (200, new))
        self.assertEqual((await self.asgi(execute, ingest(reply_block_id=2), pg_headers('ingest_valid_reply')))[0], 409)
        pg_file = source_root / new.pop('path')
        legacy_file = self.root / old.pop('path')
        self.assertEqual(old, new)
        self.assertEqual(pg_file.read_bytes(), legacy_file.read_bytes())
        self.assertEqual(new['version'], 1)

        duplicate = await self.compare(execute, ingest(reply_block_id=2), headers('ingest_duplicate_reply'), 200)
        self.assertEqual(duplicate, {'message_id': new['message_id'], 'duplicate': True})
        await self.compare(execute, ingest(text='Changed', reply_block_id=2), headers('ingest_changed_reply'), 422)

        select_history = "SELECT data FROM history WHERE entity='message' AND action='ingest'"
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            old_replies = db.execute('SELECT id,reply_block_id FROM messages').fetchall()
            old_history = json.loads(db.execute(select_history).fetchone()[0])
        async with self.engine.connect() as conn:
            new_replies = [tuple(row) for row in (await conn.execute(text('SELECT id,reply_block_id FROM messages'))).all()]
            new_history = json.loads((await conn.execute(text(select_history))).scalar_one())
        self.assertEqual(old_history, {'path': str(legacy_file.relative_to(self.root)), 'version': 1})
        self.assertEqual(new_history, {'path': str(pg_file.relative_to(source_root)), 'version': 1})
        self.assertEqual(new_replies, old_replies)
        self.assertEqual(new_replies, [(new['message_id'], 1)])
        self.assertEqual(len(list(source_root.rglob('*.txt'))), 1)

    async def test_ingest_concurrency_and_file_rollback(self):
        import platform_pg_api

        source_root = self.root.parent / 'pg-ingest-race'
        self.app = platform_pg_api.create_app(self.sessions, source_root=source_root)
        async with self.engine.begin() as conn:
            await conn.execute(text("INSERT INTO chats(name) VALUES ('Ingest race')"))
            await conn.execute(text("ALTER TABLE history ADD CONSTRAINT deny_ingest CHECK (action!='ingest')"))
        path = '/agent/v1/execute'
        request = {'command': 'ingest', 'payload': {
            'chat_id': 1, 'date': '2026-11-19', 'text': 'Some concurrent source', 'source_id': 'same',
        }}

        def headers(index):
            return {'authorization': 'Bearer ' + KEY, 'idempotency-key': f'ingest_race_{index:05d}'}

        with patch('trading.save_file', side_effect=OSError('synthetic write failure')):
            self.assertEqual((await self.asgi(path, request, headers(1)))[0], 422)
        self.assertEqual((await self.asgi(path, request, headers(1)))[0], 500)
        self.assertFalse(list(source_root.rglob('*.txt')))
        async with self.engine.begin() as conn:
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM messages')), 0)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM operations')), 0)
            await conn.execute(text("ALTER TABLE history DROP CONSTRAINT deny_ingest"))

        import platform_pg_messages
        write_file = platform_pg_messages.run_in_threadpool
        first_holds_chat_lock = asyncio.Event()
        release_writer = asyncio.Event()

        async def pause_first_write(function, *args):
            if not first_holds_chat_lock.is_set():
                first_holds_chat_lock.set()
                await release_writer.wait()
            return await write_file(function, *args)

        async def wait_for_chat_lock():
            while True:
                async with self.engine.connect() as conn:
                    blocked = await conn.scalar(text('''
                        SELECT EXISTS (
                            SELECT 1 FROM pg_stat_activity
                            WHERE datname=current_database() AND wait_event_type='Lock'
                              AND query LIKE 'SELECT id FROM chats WHERE id=%FOR UPDATE'
                        )
                    '''))
                if blocked:
                    return
                await asyncio.sleep(0.01)

        with patch.object(platform_pg_messages, 'run_in_threadpool', side_effect=pause_first_write):
            first_task = asyncio.create_task(self.asgi(path, request, headers(1)))
            second_task = None
            try:
                await asyncio.wait_for(first_holds_chat_lock.wait(), 5)
                second_task = asyncio.create_task(self.asgi(path, request, headers(2)))
                await asyncio.wait_for(wait_for_chat_lock(), 5)
            finally:
                release_writer.set()
                results = await asyncio.gather(
                    *(task for task in (first_task, second_task) if task is not None),
                )
            first, second = results
        self.assertEqual((first[0], second[0]), (200, 200))
        self.assertEqual(first[1]['message_id'], second[1]['message_id'])
        self.assertEqual(sum(result[1].get('duplicate', False) for result in (first, second)), 1)
        self.assertEqual(len(list(source_root.rglob('*.txt'))), 1)

        no_source = {**request, 'payload': {**request['payload'], 'source_id': None, 'text': 'Other source'}}
        results = await asyncio.gather(
            self.asgi(path, no_source, headers(3)), self.asgi(path, no_source, headers(4)),
        )
        self.assertTrue(all(status == 200 for status, _ in results))
        self.assertEqual(sorted(result['warnings'] for _, result in results), [[], ['possible_duplicate']])
        self.assertNotEqual(results[0][1]['message_id'], results[1][1]['message_id'])

    async def test_ingest_commit_response_loss_preserves_file_and_replays(self):
        import platform_pg_api

        source_root = self.root.parent / 'pg-ingest-commit'
        self.app = platform_pg_api.create_app(self.sessions, source_root=source_root)
        async with self.engine.begin() as conn:
            await conn.execute(text("INSERT INTO chats(name) VALUES ('Ingest commit')"))

        request = {'command': 'ingest', 'payload': {'chat_id': 1, 'text': 'Test ambiguous commit'}}
        headers = {'authorization': 'Bearer ' + KEY, 'idempotency-key': 'ingest_commit_00001'}
        auth = {'Authorization': 'Bearer ' + KEY}
        status_request = {'command': 'operation-status', 'payload': {'idempotency_key': headers['idempotency-key']}}
        await self.compare('/agent/v1/query', status_request, auth, 200)
        await self.compare('/agent/v1/query', {**status_request, 'payload': {'idempotency_key': False}}, auth, 422)
        session_class = self.sessions.class_
        commit = session_class.commit

        async def commit_then_disconnect(session):
            await commit(session)
            raise OSError('synthetic connection loss after commit')

        with patch.object(session_class, 'commit', commit_then_disconnect):
            self.assertEqual(await self.asgi('/agent/v1/execute', request, headers),
                             (500, {'error': 'Внутренняя ошибка API'}))
        files = list(source_root.rglob('*.txt'))
        self.assertEqual(len(files), 1)
        result = await self.asgi('/agent/v1/execute', request, headers)
        self.assertEqual(result[0], 200)
        self.assertEqual(source_root / result[1]['path'], files[0])
        self.assertEqual(await self.asgi('/agent/v1/query', status_request, headers), (
            200, {'found': True, 'payload_hash': trading.sha(trading.canonical(request).encode()), 'result': result[1]},
        ))
        self.assertEqual(files[0].read_text(), 'Test ambiguous commit')
        async with self.engine.connect() as conn:
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM messages')), 1)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM operations')), 1)

    async def test_agent_company_create_matches_legacy_identity_and_history(self):
        auth = {'Authorization': 'Bearer ' + KEY}
        path = '/agent/v1/execute'
        verified = {
            'name': '  Verified company  ', 'inn': '7707083893', 'inn_status': 'verified',
            'confirmation_kind': 'user', 'confirmation_source': 'Confirmation A',
        }
        for index, invalid in enumerate((
            {'name': '  '}, {'name': 'Invalid identity', 'inn': 12},
            {**verified, 'inn': 'not-an-inn'}, {**verified, 'confirmation_source': ' '},
            {'name': 'Missing with INN', 'inn': '123', 'inn_status': 'missing'},
        )):
            await self.compare(path, {'command': 'company-create', 'payload': {'company': invalid}},
                               {**auth, 'Idempotency-Key': f'company_invalid_{index:05d}'}, 422)
        for index, candidate in enumerate((
            {'name': 'No identity'},
            {'name': 'Unverified duplicate', 'inn': verified['inn']},
            verified,
            {**verified, 'name': 'Different name', 'confirmation_kind': 'document_or_external',
             'confirmation_source': 'Confirmation B'},
        )):
            headers = {**auth, 'Idempotency-Key': f'company_created_{index:05d}'}
            request = {'command': 'company-create', 'payload': {'company': candidate, 'source': 'Test evidence'}}
            result = await self.compare(path, request, headers, 200)
            self.assertEqual(result, {'company_id': min(index + 1, 3), 'existing': index == 3})
            await self.compare(path, request, headers, 200)
            await self.compare(path, {**request, 'payload': {**request['payload'], 'source':'Other evidence'}}, headers, 409)

        statements = (
            'SELECT id,name,inn,inn_status FROM companies ORDER BY id',
            "SELECT entity,entity_id,action,data FROM history WHERE entity='company' ORDER BY id",
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            expected = [db.execute(statement).fetchall() for statement in statements]
        async with self.engine.connect() as conn:
            actual = [[tuple(row) for row in (await conn.execute(text(statement))).all()]
                      for statement in statements]
        self.assertEqual(actual, expected)
        self.assertEqual([row[2] for row in actual[1]],
                         ['create', 'create', 'create', 'identity_decision', 'identity_decision'])

    async def test_concurrent_verified_company_creates_reuse_and_audit(self):
        def request(source):
            return {
                'command': 'company-create',
                'payload': {'company': {
                    'name': 'Verified concurrency ' + source, 'inn': '7707083893',
                    'inn_status': 'verified', 'confirmation_kind': 'user', 'confirmation_source': source,
                }},
            }

        def headers(number):
            return {'authorization': 'Bearer ' + KEY, 'idempotency-key': f'company_race_{number:05d}'}

        path = '/agent/v1/execute'
        first, second = await asyncio.gather(
            self.asgi(path, request('A'), headers(1)), self.asgi(path, request('B'), headers(2)),
        )
        self.assertEqual([first[0], second[0]], [200, 200])
        self.assertEqual(first[1]['company_id'], second[1]['company_id'])
        self.assertNotEqual(first[1]['existing'], second[1]['existing'])
        self.assertEqual(await self.asgi(path, request('A'), headers(1)), first)
        self.assertEqual(await self.asgi(path, request('B'), headers(2)), second)
        async with self.engine.connect() as conn:
            self.assertEqual((await conn.execute(text('SELECT count(*) FROM companies'))).scalar_one(), 1)
            self.assertEqual((await conn.execute(text('SELECT count(*) FROM operations'))).scalar_one(), 2)
            items = (await conn.execute(text("SELECT action,data FROM history WHERE entity='company' ORDER BY id"))).all()
        self.assertEqual([row.action for row in items], ['create', 'identity_decision', 'identity_decision'])
        self.assertEqual({json.loads(row.data)['confirmation_source'] for row in items[1:]}, {'A', 'B'})

    async def test_company_audit_failure_rolls_back_and_allows_retry(self):
        request = {'command': 'company-create', 'payload': {'company': {
            'name': 'Retry company', 'inn': '7707083893', 'inn_status': 'verified',
            'confirmation_kind': 'user', 'confirmation_source': 'Proof',
        }}}
        headers = {'authorization': 'Bearer ' + KEY, 'idempotency-key': 'company_retry_00001'}
        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE history ADD CONSTRAINT block_audit CHECK (action!='identity_decision')"))
        status, result = await self.asgi('/agent/v1/execute', request, headers)
        self.assertEqual((status, result), (500, {'error': 'Внутренняя ошибка API'}))
        async with self.engine.begin() as conn:
            for table in ('companies', 'history', 'operations'):
                self.assertEqual((await conn.execute(text(f'SELECT count(*) FROM {table}'))).scalar_one(), 0)
            await conn.execute(text('ALTER TABLE history DROP CONSTRAINT block_audit'))
        status, result = await self.asgi('/agent/v1/execute', request, headers)
        self.assertEqual(status, 200)
        self.assertFalse(result['existing'])

    async def test_v1_migration_rolls_back_on_ddl_failure_and_preserves_chat_data(self):
        from sqlalchemy.exc import SQLAlchemyError

        import platform_pg_agent_operations
        schema = 'test_v1_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with engine.begin() as conn:
                await self.migration._migrate_v1(conn)
                await conn.execute(text('CREATE INDEX unique_verified_inn ON chats(name)'))
            payload, key = {'name': 'Before migration', 'platform': 'telegram'}, 'v1_chat_migrate_001'
            with self.assertRaises(self.migration.SchemaError):
                await platform_pg_agent_operations.execute(sessions, 'chat', payload, key)
            # Seed historical writes using the schema version the old executable expected.
            with patch.object(self.migration, 'VERSION', 1):
                result = await platform_pg_agent_operations.execute(sessions, 'chat', payload, key)

            statements = (
                'SELECT id,name,recipient FROM chats ORDER BY id',
                'SELECT * FROM history ORDER BY id',
                'SELECT * FROM operations ORDER BY key',
            )
            async with engine.connect() as conn:
                before = [(await conn.execute(text(statement))).all() for statement in statements]
                with self.assertRaises(self.migration.SchemaError):
                    await self.migration.check_schema(conn)
            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertIsNone((await conn.execute(text("SELECT to_regclass('companies')"))).scalar_one())
                self.assertEqual((await conn.execute(text('SELECT version FROM platform_schema_version'))).scalar_one(), 1)
                self.assertEqual([(await conn.execute(text(statement))).all() for statement in statements], before)
                await conn.execute(text('DROP INDEX unique_verified_inn'))

            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertIsNotNone((await conn.execute(text("SELECT to_regclass('companies')"))).scalar_one())
                self.assertEqual([(await conn.execute(text(statement))).all() for statement in statements], before)
            self.assertEqual(await platform_pg_agent_operations.execute(sessions, 'chat', payload, key), result)
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_v2_message_migration_is_atomic_and_preserves_companies(self):
        from sqlalchemy.exc import SQLAlchemyError

        schema = 'test_v2_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            async with engine.begin() as conn:
                await self.migration._migrate_v1(conn)
                await self.migration._migrate_v2(conn)
                await conn.execute(text("INSERT INTO chats(name) VALUES ('Previously migrated chat')"))
                await conn.execute(text("INSERT INTO companies(name, inn_status) VALUES ('Previously migrated company', 'missing')"))
                await conn.execute(text('CREATE INDEX messages_chat_sha256_idx ON chats(name)'))
            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertIsNone((await conn.execute(text("SELECT to_regclass('messages')"))).scalar_one())
                self.assertEqual((await conn.execute(text('SELECT version FROM platform_schema_version'))).scalar_one(), 2)
                await conn.execute(text('DROP INDEX messages_chat_sha256_idx'))
            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertEqual((await conn.execute(text('SELECT name FROM chats'))).scalar_one(), 'Previously migrated chat')
                self.assertEqual((await conn.execute(text('SELECT name FROM companies'))).scalar_one(), 'Previously migrated company')
                self.assertEqual((await conn.execute(text('SELECT count(*) FROM messages'))).scalar_one(), 0)
                self.assertIsNotNone((await conn.execute(text("SELECT to_regclass('messages_chat_sha256_idx')"))).scalar_one())
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_message_schema_matches_sqlite_provenance_and_uniqueness(self):
        from sqlalchemy.exc import IntegrityError

        original = {
            'chat_id': 1, 'date': '2026-11-19', 'time': '12:34', 'author': 'Автор',
            'source_id': 'message-1', 'version': 1, 'text': 'Исходный текст',
            'path': 'чаты/original.txt', 'sha256': 'content', 'source_file': 'сырой экспорт.txt',
            'source_heading': 'Заголовок', 'source_copy_path': 'чаты/copied.txt',
            'source_copy_sha256': 'copy', 'reply_block_id': None, 'registered_at': '2026-11-19T12:34:05+01:00',
        }
        rows = (
            original,
            {**original, 'version': 2, 'path': 'чаты/edited.txt'},
            {**original, 'source_id': None, 'path': 'чаты/independent-1.txt'},
            {**original, 'source_id': None, 'path': 'чаты/independent-2.txt'},
        )
        invalid = (
            {**original, 'chat_id': 99, 'path': 'no-such-chat.txt'},
            {**original, 'path': 'duplicate-source-version.txt'},
            {**original, 'source_id': 'another-message', 'version': 99},
            {**original, 'source_id': 'reply', 'path': 'reply.txt', 'reply_block_id': 1},
        )
        columns = ', '.join(original)
        values = ', '.join(':' + field for field in original)
        insert = f'INSERT INTO messages({columns}) VALUES ({values})'
        select = f'SELECT id, {columns} FROM messages ORDER BY id'
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute("INSERT INTO chats(name) VALUES ('Message source')")
            db.executemany(insert, rows)
            expected = db.execute(select).fetchall()
            for row in invalid:
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(insert, row)

        async with self.engine.begin() as conn:
            await conn.execute(text("INSERT INTO chats(name) VALUES ('Message source')"))
            await conn.execute(text(insert), list(rows))
            actual = (await conn.execute(text(select))).all()
            self.assertEqual([tuple(row) for row in actual], expected)
        for row in invalid:
            with self.assertRaises(IntegrityError):
                async with self.engine.begin() as conn:
                    await conn.execute(text(insert), row)

    async def test_v3_offer_migration_rolls_back_and_preserves_messages(self):
        from sqlalchemy.exc import SQLAlchemyError

        schema = 'test_v3_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            async with engine.begin() as conn:
                for migrate in self.migration.MIGRATIONS[:3]:
                    await migrate(conn)
                await conn.execute(text("INSERT INTO chats(name) VALUES ('Previous chat')"))
                await conn.execute(text("INSERT INTO companies(name, inn_status) VALUES ('Previous company', 'missing')"))
                await conn.execute(text("""
                    INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                    VALUES (1,'2026-11-19',1,'Previous message','previous.txt','previous-hash','2026-11-19')
                """))
                await conn.execute(text('CREATE TABLE terms (marker TEXT NOT NULL)'))
                await conn.execute(text("INSERT INTO terms(marker) VALUES ('Existing relation')"))

            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 3)
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('offers')")))
                self.assertEqual(await conn.scalar(text('SELECT marker FROM terms')), 'Existing relation')
                await conn.execute(text('DROP TABLE terms'))

            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), self.migration.VERSION)
                self.assertEqual((await conn.execute(text("""
                    SELECT c.name, co.name, m.text, m.path, m.sha256
                    FROM messages m JOIN chats c ON c.id=m.chat_id CROSS JOIN companies co
                """))).one(), ('Previous chat', 'Previous company', 'Previous message', 'previous.txt', 'previous-hash'))
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM offers')), 0)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM terms')), 0)
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_clean_offer_schema_matches_sqlite_constraints_and_term_versions(self):
        from sqlalchemy.exc import IntegrityError

        setup = (
            "INSERT INTO chats(name) VALUES ('Offer source')",
            "INSERT INTO companies(name,inn_status) VALUES ('Offer company','missing')",
            """
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
            """,
            "INSERT INTO offers(company_id,message_id) VALUES (1,1)",
            """INSERT INTO terms(offer_id,data) VALUES (1,'{"notes":"Первая редакция"}')""",
            "UPDATE terms SET active=0 WHERE id=1",
            """INSERT INTO terms(offer_id,data,previous_id) VALUES (1,'{"notes":"Новая редакция"}',1)""",
            # The SQLite schema limits previous_id to an existing term, even for another offer.
            "INSERT INTO offers(company_id,message_id) VALUES (1,1)",
            "INSERT INTO terms(offer_id,data,previous_id) VALUES (2,'{}',2)",
        )
        invalid = (
            'INSERT INTO offers(company_id,message_id) VALUES (7,1)',
            'INSERT INTO offers(company_id,message_id) VALUES (1,7)',
            'INSERT INTO offers(company_id,message_id) VALUES (NULL,1)',
            'INSERT INTO offers(id,company_id,message_id) VALUES (1,1,1)',
            "INSERT INTO terms(offer_id,data) VALUES (7,'{}')",
            'INSERT INTO terms(offer_id,data) VALUES (1,NULL)',
            "INSERT INTO terms(offer_id,data,active) VALUES (1,'{}',2)",
            "INSERT INTO terms(id,offer_id,data,previous_id) VALUES (99,1,'{}',7)",
            "INSERT INTO terms(id,offer_id,data) VALUES (1,1,'{}')",
        )
        selects = (
            'SELECT id,company_id,message_id FROM offers ORDER BY id',
            'SELECT id,offer_id,data,active,previous_id FROM terms ORDER BY id',
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement in setup:
                db.execute(statement)
            expected = [db.execute(statement).fetchall() for statement in selects]
            for statement in invalid:
                with self.subTest(backend='SQLite', statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)

        async with self.engine.begin() as conn:
            self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), self.migration.VERSION)
            for statement in setup:
                await conn.execute(text(statement))
            actual = [[tuple(row) for row in (await conn.execute(text(statement))).all()] for statement in selects]
            self.assertEqual(actual, expected)
            self.assertEqual([row[3:] for row in actual[1]], [(0, None), (1, 1), (1, 2)])
        for statement in invalid:
            with self.subTest(backend='PostgreSQL', statement=statement), self.assertRaises(IntegrityError):
                async with self.engine.begin() as conn:
                    await conn.execute(text(statement))

    async def test_v4_request_migration_rolls_back_and_preserves_offer_versions(self):
        from sqlalchemy.exc import SQLAlchemyError

        schema = 'test_v4_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            async with engine.begin() as conn:
                for migrate in self.migration.MIGRATIONS[:4]:
                    await migrate(conn)
                await conn.execute(text("INSERT INTO chats(name) VALUES ('Existing chat')"))
                await conn.execute(text("INSERT INTO companies(name,inn_status) VALUES ('Existing company','missing')"))
                await conn.execute(text("""
                    INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                    VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
                """))
                await conn.execute(text('INSERT INTO offers(company_id,message_id) VALUES (1,1)'))
                await conn.execute(text("INSERT INTO terms(offer_id,data,active) VALUES (1,'old',0)"))
                await conn.execute(text("INSERT INTO terms(offer_id,data,previous_id) VALUES (1,'new',1)"))
                await conn.execute(text("""
                    ALTER TABLE platform_schema_version ADD CONSTRAINT simulated_migration_failure CHECK (version < 5)
                """))

            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 4)
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('requests')")))
                await conn.execute(text('ALTER TABLE platform_schema_version DROP CONSTRAINT simulated_migration_failure'))

            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), self.migration.VERSION)
                rows = (await conn.execute(text("""
                    SELECT o.company_id, o.message_id, m.path, t.id, t.data, t.active, t.previous_id
                    FROM offers o JOIN terms t ON t.offer_id=o.id JOIN messages m ON m.id=o.message_id
                    ORDER BY t.id
                """))).all()
                self.assertEqual(rows, [
                    (1, 1, 'source.txt', 1, 'old', 0, None), (1, 1, 'source.txt', 2, 'new', 1, 1),
                ])
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM requests')), 0)
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_clean_request_schema_matches_sqlite_constraints_and_multiple_requests(self):
        from sqlalchemy.exc import IntegrityError

        setup = (
            "INSERT INTO chats(name) VALUES ('Request source')",
            """
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
            """,
            """INSERT INTO requests(message_id,data) VALUES (1,'{"notes":"Первая заявка"}')""",
            """INSERT INTO requests(message_id,data) VALUES (1,'{"notes":"Вторая заявка"}')""",
        )
        invalid = (
            "INSERT INTO requests(message_id,data) VALUES (7,'{}')",
            "INSERT INTO requests(message_id,data) VALUES (NULL,'{}')",
            'INSERT INTO requests(message_id,data) VALUES (1,NULL)',
            "INSERT INTO requests(id,message_id,data) VALUES (1,1,'{}')",
        )
        select = 'SELECT id,message_id,data FROM requests ORDER BY id'
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement in setup:
                db.execute(statement)
            expected = db.execute(select).fetchall()
            for statement in invalid:
                with self.subTest(backend='SQLite', statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)

        async with self.engine.begin() as conn:
            self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), self.migration.VERSION)
            for statement in setup:
                await conn.execute(text(statement))
            actual = [tuple(row) for row in (await conn.execute(text(select))).all()]
            self.assertEqual(actual, expected)
            self.assertEqual([row[1] for row in actual], [1, 1])
        for statement in invalid:
            with self.subTest(backend='PostgreSQL', statement=statement), self.assertRaises(IntegrityError):
                async with self.engine.begin() as conn:
                    await conn.execute(text(statement))

    async def test_v5_invoice_migration_rolls_back_and_preserves_offer_and_request(self):
        from sqlalchemy.exc import SQLAlchemyError

        schema = 'test_v5_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            async with engine.begin() as conn:
                for migrate in self.migration.MIGRATIONS[:5]:
                    await migrate(conn)
                await conn.execute(text("INSERT INTO chats(name) VALUES ('Existing chat')"))
                await conn.execute(text("INSERT INTO companies(name,inn_status) VALUES ('Existing company','missing')"))
                await conn.execute(text("""
                    INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                    VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
                """))
                await conn.execute(text('INSERT INTO offers(company_id,message_id) VALUES (1,1)'))
                await conn.execute(text("INSERT INTO terms(offer_id,data) VALUES (1,'Existing terms')"))
                await conn.execute(text("INSERT INTO requests(message_id,data) VALUES (1,'Existing request')"))
                await conn.execute(text('CREATE TABLE invoice_offers (marker TEXT NOT NULL)'))
                await conn.execute(text("INSERT INTO invoice_offers(marker) VALUES ('Existing relation')"))

            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 5)
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('invoices')")))
                self.assertEqual(await conn.scalar(text('SELECT marker FROM invoice_offers')), 'Existing relation')
                await conn.execute(text('DROP TABLE invoice_offers'))

            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), self.migration.VERSION)
                row = (await conn.execute(text("""
                    SELECT o.company_id, m.path, t.data, r.data
                    FROM offers o JOIN terms t ON t.offer_id=o.id JOIN messages m ON m.id=o.message_id
                    JOIN requests r ON r.message_id=m.id
                """))).one()
                self.assertEqual(row, (1, 'source.txt', 'Existing terms', 'Existing request'))
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM invoices')), 0)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM invoice_offers')), 0)
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_clean_invoice_schema_matches_sqlite_constraints_and_links(self):
        from sqlalchemy.exc import IntegrityError

        setup = (
            "INSERT INTO chats(name) VALUES ('Invoice source')",
            "INSERT INTO companies(name,inn_status) VALUES ('Invoice company','missing')",
            """
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
            """,
            'INSERT INTO offers(company_id,message_id) VALUES (1,1), (1,1), (1,1)',
            """
                INSERT INTO invoices(company_id,message_id,data,created_at) VALUES
                    (1,1,'{"number":"Первый"}','2026-11-19T10:00'),
                    (1,1,'{"number":"Второй"}','2026-11-19T11:00')
            """,
            "INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,1,'Причина 1'),(2,1,'Причина 2')",
        )
        invalid = (
            "INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (7,1,'{}','2026-11-19')",
            "INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,7,'{}','2026-11-19')",
            "INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,NULL,'2026-11-19')",
            "INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,'{}',NULL)",
            "INSERT INTO invoices(id,company_id,message_id,data,created_at) VALUES (1,1,1,'{}','2026-11-19')",
            "INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (7,1,'Unknown offer')",
            "INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (3,7,'Unknown invoice')",
            "INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (3,NULL,'Missing invoice')",
            'INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (3,2,NULL)',
            "INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,2,'Already linked')",
        )
        selects = (
            'SELECT id,company_id,message_id,data,created_at FROM invoices ORDER BY id',
            'SELECT offer_id,invoice_id,reason FROM invoice_offers ORDER BY offer_id',
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement in setup:
                db.execute(statement)
            expected = [db.execute(statement).fetchall() for statement in selects]
            for statement in invalid:
                with self.subTest(backend='SQLite', statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)

        async with self.engine.begin() as conn:
            self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), self.migration.VERSION)
            for statement in setup:
                await conn.execute(text(statement))
            actual = [[tuple(row) for row in (await conn.execute(text(statement))).all()] for statement in selects]
            self.assertEqual(actual, expected)
            self.assertEqual([row[1:3] for row in actual[0]], [(1, 1), (1, 1)])
            self.assertEqual([row[:2] for row in actual[1]], [(1, 1), (2, 1)])
        for statement in invalid:
            with self.subTest(backend='PostgreSQL', statement=statement), self.assertRaises(IntegrityError):
                async with self.engine.begin() as conn:
                    await conn.execute(text(statement))

    async def test_agent_invoice_create_matches_legacy_normalization_and_history(self):
        statements = (
            "INSERT INTO chats(name) VALUES ('Invoice source')",
            "INSERT INTO companies(name,inn_status) VALUES ('Invoice company','missing')",
            """
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
            """,
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            for statement in statements:
                db.execute(statement)
            db.commit()
        async with self.engine.begin() as conn:
            for statement in statements:
                await conn.execute(text(statement))

        auth = {'Authorization': 'Bearer ' + KEY}
        path = '/agent/v1/execute'
        base = {'company_id': 1, 'message_id': 1, 'reason': 'Operator source'}
        invalid = (
            {'reason': ' '}, {'company_id': True}, {'company_id': 7}, {'message_id': 7},
            {'data': None}, {'data': {'external_field': 'x'}}, {'data': {'number': 42}},
            {'data': {'date': '2026-02-29'}}, {'data': {'due_date': 'bad'}},
            {'data': {'amount': 1}}, {'data': {'amount': '-0.01'}}, {'data': {'amount': 'Infinity'}},
            {'data': {'amount': 'not a number'}}, {'data': {'field_provenance': []}},
            {'data': {'number': '42', 'field_provenance': {
                'number': {'document_id': 1, 'operator_text': 'Document evidence'},
            }}},
            {'data': {'discrepancies': [' ']}}, {'data': {'discrepancies': 'not a list'}},
        )
        for index, changes in enumerate(invalid):
            request = {'command': 'invoice-create', 'payload': {**base, 'data': {}, **changes}}
            await self.compare(path, request, {**auth, 'Idempotency-Key': f'invoice_invalid_{index:05d}'}, 422)

        data = {'number': '42', 'date': '2026-11-19', 'due_date': '2026-11-20', 'amount': '0002,50',
                'currency': 'RUB', 'subject': 'Материалы', 'vat': None, 'description': 'Поставка',
                'field_provenance': {}, 'discrepancies': ['Срок сверить']}
        request = {'command': 'invoice-create', 'payload': {**base, 'data': data}}
        first_headers = {**auth, 'Idempotency-Key': 'invoice_created_00001'}
        self.assertEqual(await self.compare(path, request, first_headers, 200), {'invoice_id': 1})
        self.assertEqual(await self.compare(path, request, first_headers, 200), {'invoice_id': 1})
        await self.compare(path, {**request, 'payload': {**request['payload'], 'reason': 'Other source'}},
                           first_headers, 409)
        self.assertEqual(await self.compare(path, request, {**auth, 'Idempotency-Key': 'invoice_created_00002'}, 200),
                         {'invoice_id': 2})
        self.assertEqual(await self.compare(path, {**request, 'payload': {**base, 'data': {}}},
                                            {**auth, 'Idempotency-Key': 'invoice_created_00003'}, 200),
                         {'invoice_id': 3})

        queries = (
            'SELECT id,company_id,message_id,data FROM invoices ORDER BY id',
            "SELECT entity_id,action,data FROM history WHERE entity='invoice' ORDER BY id",
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            expected = [db.execute(query).fetchall() for query in queries]
        async with self.engine.connect() as conn:
            actual = [[tuple(row) for row in (await conn.execute(text(query))).all()] for query in queries]
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM operations')), 3)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM invoice_offers')), 0)
            self.assertEqual(await conn.scalar(text("SELECT count(*) FROM invoices WHERE created_at <> ''")), 3)
        self.assertEqual(actual, expected)
        self.assertEqual(json.loads(actual[0][0][3]), {**data, 'amount': '2.50'})
        self.assertEqual(json.loads(actual[1][0][2]), {**base, 'data': {**data, 'amount': '2.50'}})

    async def test_invoice_create_rolls_back_on_audit_failure_and_can_retry(self):
        async with self.engine.begin() as conn:
            await conn.execute(text("INSERT INTO chats(name) VALUES ('Invoice source')"))
            await conn.execute(text("INSERT INTO companies(name,inn_status) VALUES ('Invoice company','missing')"))
            await conn.execute(text("""
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
            """))
            await conn.execute(text("ALTER TABLE history ADD CONSTRAINT deny_invoice_create CHECK (entity <> 'invoice')"))
        request = {'command': 'invoice-create', 'payload': {
            'company_id': 1, 'message_id': 1, 'data': {'amount': '2,50'}, 'reason': 'Written evidence',
        }}
        headers = {'authorization': 'Bearer ' + KEY, 'idempotency-key': 'invoice_audit_rollback_01'}
        path = '/agent/v1/execute'
        self.assertEqual(await self.asgi(path, request, headers), (500, {'error': 'Внутренняя ошибка API'}))
        async with self.engine.begin() as conn:
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM invoices')), 0)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM history')), 0)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM operations')), 0)
            await conn.execute(text('ALTER TABLE history DROP CONSTRAINT deny_invoice_create'))

        result = await self.asgi(path, request, headers)
        self.assertEqual(result[0], 200)
        self.assertEqual(await self.asgi(path, request, headers), result)
        async with self.engine.connect() as conn:
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM invoices')), 1)
            self.assertEqual(await conn.scalar(text("SELECT count(*) FROM history WHERE entity='invoice' AND action='create'")), 1)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM operations')), 1)

    async def test_v6_block_migration_failure_preserves_reply_guard_and_existing_data(self):
        from sqlalchemy.exc import SQLAlchemyError

        schema = 'test_v6_blocks_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            async with engine.begin() as conn:
                for migrate in self.migration.MIGRATIONS[:6]:
                    await migrate(conn)
                await conn.execute(text("INSERT INTO chats(name) VALUES ('Existing chat')"))
                await conn.execute(text("""
                    INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                    VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
                """))
                await conn.execute(text("""
                    ALTER TABLE platform_schema_version ADD CONSTRAINT halt_v7 CHECK (version < 7)
                """))

            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 6)
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('blocks')")))
                self.assertEqual(await conn.scalar(text("""
                    SELECT count(*) FROM pg_constraint
                    WHERE conrelid=to_regclass('messages') AND conname='messages_reply_block_pending'
                """)), 1)
                self.assertEqual(await conn.scalar(text('SELECT path FROM messages')), 'source.txt')
                await conn.execute(text('ALTER TABLE platform_schema_version DROP CONSTRAINT halt_v7'))

            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertEqual(await conn.scalar(text('SELECT path FROM messages')), 'source.txt')
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM blocks')), 0)
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_clean_block_schema_matches_sqlite_and_links_reply_message(self):
        from sqlalchemy.exc import IntegrityError

        setup = (
            "INSERT INTO chats(name) VALUES ('Source chat')",
            """
                INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,'2026-11-19',:items,'[]','{}','plan-hash','Text','2026-11-19')
            """,
            """
                INSERT INTO messages(chat_id,date,version,text,path,sha256,reply_block_id,registered_at)
                VALUES (1,'2026-11-19',1,'Reply','reply.txt','source-hash',1,'2026-11-19')
            """,
        )
        params = {"items": '[{"term_id":4}]'}
        invalid = (
            """
                INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (99,'2026-11-19','[]','[]','{}','plan-hash','Text','2026-11-19')
            """,
            """
                INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,'2026-11-19',NULL,'[]','{}','plan-hash','Text','2026-11-19')
            """,
            """
                INSERT INTO messages(chat_id,date,version,text,path,sha256,reply_block_id,registered_at)
                VALUES (1,'2026-11-19',1,'Reply','invalid.txt','source-hash',99,'2026-11-19')
            """,
            'DELETE FROM blocks WHERE id=1',
        )
        result = """
            SELECT b.id,b.chat_id,b.date,b.items,b.documents,b.plan_data,b.plan_hash,b.text,b.created_at,m.path
            FROM blocks b JOIN messages m ON m.reply_block_id=b.id
        """
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement in setup:
                db.execute(statement, params)
            expected = db.execute(result).fetchall()
            for statement in invalid:
                with self.subTest(backend='SQLite', statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)

        async with self.engine.begin() as conn:
            for statement in setup:
                await conn.execute(text(statement), params)
            actual = [tuple(row) for row in (await conn.execute(text(result))).all()]
            self.assertEqual(actual, expected)
        for statement in invalid:
            with self.subTest(backend='PostgreSQL', statement=statement), self.assertRaises(IntegrityError):
                async with self.engine.begin() as conn:
                    await conn.execute(text(statement))

    async def _wait_import_lock(self, pattern):
        while True:
            async with self.engine.connect() as conn:
                blocked = await conn.scalar(text("""
                    SELECT EXISTS (
                        SELECT 1 FROM pg_stat_activity
                        WHERE datname=current_database() AND wait_event_type='Lock' AND query LIKE :pattern
                    )
                """), {'pattern': pattern})
            if blocked:
                return
            await asyncio.sleep(0.01)

    async def _configure_import_fixture(self):
        import platform_pg_api

        source_root = self.root.parent / 'pg-write-import'
        original = 'Источник: ставка 2,50 процента'
        for root in (self.root, source_root):
            root.mkdir(exist_ok=True)
            (root / 'import-source.txt').write_text(original, encoding='utf-8')
        self.app = platform_pg_api.create_app(self.sessions, source_root=source_root)
        statements = (
            "INSERT INTO chats(name) VALUES ('Import chat')",
            "INSERT INTO chats(name) VALUES ('Other chat')",
            "INSERT INTO companies(name,inn_status) VALUES ('Invoice company','missing')",
            '''INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
               VALUES (1,'2026-11-19',1,:original,'import-source.txt',:digest,'2026-11-19')''',
            '''INSERT INTO invoices(company_id,message_id,data,created_at)
               VALUES (1,1,'{}','2026-11-19')''',
        )
        params = {'original': original, 'digest': trading.sha(original.encode())}
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement in statements:
                db.execute(statement, params)
            db.commit()
        async with self.engine.begin() as conn:
            for statement in statements:
                await conn.execute(text(statement), params)
        return source_root, original

    async def test_import_mixed_offers_provenance_requests_and_audit_match_sqlite(self):
        root, original = await self._configure_import_fixture()
        verified = {'name': 'Verified supplier', 'inn': '7707083893', 'inn_status': 'verified',
                    'confirmation_kind': 'user', 'confirmation_source': 'First decision'}
        provenance = {'rate': {'message_id': 1, 'quote': '2,50 процента'}}
        data = {'message_id': 1, 'offers': [
            {'company': {'name': 'New ordinary supplier'}, 'terms': [
                {'category': 'First', 'rate': '2,50', 'field_provenance': provenance},
                {'category': 'Second', 'rate': 0},
            ]},
            {'company_id': 1, 'invoice_id': 1, 'invoice_link_reason': 'Explicit invoice link',
             'terms': [{'category': 'Invoice'}]},
            {'company': verified, 'terms': [{'category': 'Verified'}]},
            {'company': {**verified, 'name': 'Ignored duplicate name', 'confirmation_source': 'Second decision'},
             'terms': [{'category': 'Verified reuse'}]},
        ], 'requests': [{'text': 'Запрос'}, {'kind': 'mention', 'text': 'Упоминание'}]}
        request = {'command': 'import', 'payload': data}
        path = '/agent/v1/execute'
        auth = {'Authorization': 'Bearer ' + KEY}
        headers = {**auth, 'Idempotency-Key': 'import_mixed_write_00001'}
        await self.compare(path, {**request, 'payload': {**data, 'preview': True}},
                           {**auth, 'Idempotency-Key': 'import_bad_preview_00001'}, 422)
        try:
            (root / 'import-source.txt').write_text('Changed', encoding='utf-8')
            status, _ = await self.asgi(path, request, {
                'authorization': 'Bearer ' + KEY, 'idempotency-key': headers['Idempotency-Key'],
            })
            self.assertEqual(status, 422)
            async with self.engine.connect() as conn:
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM offers')), 0)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM operations')), 0)
        finally:
            (root / 'import-source.txt').write_text(original, encoding='utf-8')

        result = await self.compare(path, request, headers, 200)
        self.assertEqual(result, {'company_ids': [2, 1, 3, 3], 'term_ids': [1, 2, 3, 4, 5], 'request_ids': [1, 2]})
        self.assertEqual(await self.compare(path, request, headers, 200), result)
        await self.compare(path, {**request, 'payload': {**data, 'requests': []}}, headers, 409)
        await self.compare(path, request, {**auth, 'Idempotency-Key': 'import_mixed_write_00002'}, 422)

        selects = (
            'SELECT id,name,inn,inn_status FROM companies ORDER BY id',
            'SELECT id,company_id,message_id FROM offers ORDER BY id',
            'SELECT id,offer_id,data,active,previous_id FROM terms ORDER BY id',
            'SELECT id,message_id,data FROM requests ORDER BY id',
            'SELECT offer_id,invoice_id,reason FROM invoice_offers ORDER BY offer_id',
            'SELECT entity,entity_id,action,data FROM history ORDER BY id',
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            expected = [db.execute(query).fetchall() for query in selects]
        async with self.engine.connect() as conn:
            actual = [[tuple(row) for row in (await conn.execute(text(query))).all()] for query in selects]
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM operations')), 1)
        self.assertEqual(actual, expected)
        self.assertEqual(json.loads(actual[2][0][2])['rate'], '2.50')
        company_audit = [row for row in actual[-1] if row[0] == 'company']
        self.assertEqual([row[2] for row in company_audit], ['identity_decision', 'identity_decision'])
        self.assertEqual([json.loads(row[3])['reason'] for row in company_audit], ['First decision', 'Second decision'])

    async def test_import_empty_and_reply_validation_match_sqlite(self):
        await self._configure_import_fixture()
        path = '/agent/v1/execute'
        auth = {'Authorization': 'Bearer ' + KEY}
        empty = {'command': 'import', 'payload': {'message_id': 1}}
        for number in range(2):
            self.assertEqual(await self.compare(path, empty, {
                **auth, 'Idempotency-Key': f'import_empty_{number:05d}',
            }, 200), {'company_ids': [], 'term_ids': [], 'request_ids': []})
        statements = (
            'INSERT INTO offers(company_id,message_id) VALUES (1,1)',
            """INSERT INTO terms(offer_id,data) VALUES (1,'{}'),(1,'{}')""",
            '''INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
               VALUES (1,'2026-11-19','[{"term_id": 1}]','[]','{}','hash','Sent','2026-11-19')''',
            '''INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
               VALUES (2,'2026-11-19','[]','[]','{}','hash','Other','2026-11-19')''',
            '''INSERT INTO messages(chat_id,date,version,text,path,sha256,reply_block_id,registered_at)
               VALUES (1,'2026-11-19',1,'Reply','reply.txt','hash',1,'2026-11-19')''',
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement in statements:
                db.execute(statement)
            db.commit()
        async with self.engine.begin() as conn:
            for statement in statements:
                await conn.execute(text(statement))
        for number, invalid in enumerate((
            {'offers': [{'company_id': 1, 'terms': [{'category': 'No explicit offer'}]}]},
            {'requests': [{'text': 'No explicit kind'}]},
            {'requests': [{'kind': 'request', 'text': 'Wrong term', 'term_id': 2}]},
            {'requests': [{'kind': 'request', 'text': 'Wrong block', 'block_id': 2}]},
        )):
            await self.compare(path, {'command': 'import', 'payload': {'message_id': 2, **invalid}},
                               {**auth, 'Idempotency-Key': f'import_bad_reply_{number:05d}'}, 422)
        reply = {'message_id': 2, 'offers': [{'kind': 'offer', 'company_id': 1,
                                            'terms': [{'category': 'Reply offer'}]}],
                 'requests': [{'kind': 'request', 'text': 'Reply', 'term_id': 1}]}
        self.assertEqual(await self.compare(path, {'command': 'import', 'payload': reply},
                                            {**auth, 'Idempotency-Key': 'import_valid_reply_00001'}, 200),
                         {'company_ids': [1], 'term_ids': [3], 'request_ids': [1]})

    async def test_import_rolls_back_late_and_serializes_on_source(self):
        import platform_pg_import

        await self._configure_import_fixture()
        path = '/agent/v1/execute'
        request = {'command': 'import', 'payload': {'message_id': 1, 'offers': [
            {'company': {'name': 'Rollback supplier'}, 'terms': [{'category': 'Normal term'}]},
            {'company_id': 1, 'invoice_id': 1, 'invoice_link_reason': 'Operator evidence',
             'terms': [{'category': 'Invoice term'}]},
        ], 'requests': [{'text': 'First request'}, {'text': 'Reject this request'}]}}
        auth = {'authorization': 'Bearer ' + KEY}
        first_headers = {**auth, 'idempotency-key': 'import_late_rollback_01'}
        second_headers = {**auth, 'idempotency-key': 'import_late_rollback_02'}
        async with self.engine.begin() as conn:
            await conn.execute(text("""
                ALTER TABLE requests ADD CONSTRAINT simulated_late_import_failure CHECK (data NOT LIKE '%Reject%')
            """))
        self.assertEqual(await self.asgi(path, request, first_headers), (500, {'error': 'Внутренняя ошибка API'}))
        async with self.engine.begin() as conn:
            for table in ('offers', 'terms', 'invoice_offers', 'requests', 'history', 'operations'):
                self.assertEqual(await conn.scalar(text(f'SELECT count(*) FROM {table}')), 0, table)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM companies')), 1)
            await conn.execute(text('ALTER TABLE requests DROP CONSTRAINT simulated_late_import_failure'))

        prepare = platform_pg_import.prepare_import
        first_has_message_lock = asyncio.Event()
        release_writer = asyncio.Event()

        async def hold_first(*args, **kwargs):
            prepared = await prepare(*args, **kwargs)
            if not first_has_message_lock.is_set():
                first_has_message_lock.set()
                await release_writer.wait()
            return prepared

        with patch.object(platform_pg_import, 'prepare_import', side_effect=hold_first):
            first_task = asyncio.create_task(self.asgi(path, request, first_headers))
            second_task = None
            try:
                await asyncio.wait_for(first_has_message_lock.wait(), 5)
                second_task = asyncio.create_task(self.asgi(path, request, second_headers))
                await asyncio.wait_for(self._wait_import_lock('SELECT * FROM messages WHERE id=%FOR UPDATE'), 5)
            finally:
                release_writer.set()
                results = await asyncio.gather(*(task for task in (first_task, second_task) if task is not None))
        first, second = results
        self.assertEqual(first[0], 200)
        self.assertEqual(second[0], 422)
        self.assertEqual(await self.asgi(path, request, first_headers), first)
        self.assertEqual(len(first[1]['term_ids']), 2)
        self.assertEqual(len(first[1]['request_ids']), 2)
        async with self.engine.connect() as conn:
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM offers')), 2)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM terms')), 2)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM invoice_offers')), 1)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM requests')), 2)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM operations')), 1)

    async def test_import_opposite_new_verified_identities_serialize_without_reordering(self):
        import platform_pg_companies

        await self._configure_import_fixture()
        async with self.engine.begin() as conn:
            await conn.execute(text("""
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (2,'2026-11-19',1,'Other source','other.txt','hash','2026-11-19')
            """))

        def offer(label, inn):
            return {'company': {'name': label, 'inn': inn, 'inn_status': 'verified',
                                'confirmation_kind': 'user', 'confirmation_source': label},
                    'terms': [{'category': label}]}

        a, b = offer('A', '7707083893'), offer('B', '7736050003')
        first_request = {'command': 'import', 'payload': {'message_id': 1, 'offers': [a, b]}}
        second_request = {'command': 'import', 'payload': {'message_id': 2, 'offers': [b, a]}}
        path = '/agent/v1/execute'
        auth = {'authorization': 'Bearer ' + KEY}
        first_headers = {**auth, 'idempotency-key': 'import_company_order_01'}
        second_headers = {**auth, 'idempotency-key': 'import_company_order_02'}
        first_identity_created = asyncio.Event()
        release_writer = asyncio.Event()
        create = platform_pg_companies.create

        async def hold_first(*args, **kwargs):
            result = await create(*args, **kwargs)
            if not first_identity_created.is_set():
                first_identity_created.set()
                await release_writer.wait()
            return result

        with patch.object(platform_pg_companies, 'create', side_effect=hold_first):
            first_task = asyncio.create_task(self.asgi(path, first_request, first_headers))
            second_task = None
            try:
                await asyncio.wait_for(first_identity_created.wait(), 5)
                second_task = asyncio.create_task(self.asgi(path, second_request, second_headers))
                await asyncio.wait_for(self._wait_import_lock('%pg_advisory_xact_lock%'), 5)
            finally:
                release_writer.set()
                results = await asyncio.gather(*(task for task in (first_task, second_task) if task is not None))
        first, second = results
        self.assertEqual([first[0], second[0]], [200, 200])
        self.assertEqual(first[1]['company_ids'], [2, 3])
        self.assertEqual(second[1]['company_ids'], [3, 2])
        async with self.engine.connect() as conn:
            self.assertEqual(await conn.scalar(text("SELECT count(*) FROM companies WHERE inn_status='verified'")), 2)
            rows = (await conn.execute(text("""
                SELECT o.message_id, c.inn, t.data
                FROM offers o JOIN companies c ON c.id=o.company_id JOIN terms t ON t.offer_id=o.id
                ORDER BY o.id
            """))).all()
        self.assertEqual([(row[0], row[1], json.loads(row[2])['category']) for row in rows], [
            (1, '7707083893', 'A'), (1, '7736050003', 'B'),
            (2, '7736050003', 'B'), (2, '7707083893', 'A'),
        ])

    async def test_v7_pricing_vat_migration_rolls_back_and_preserves_existing_data(self):
        from sqlalchemy.exc import SQLAlchemyError

        schema = 'test_v7_pricing_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            async with engine.begin() as conn:
                for migrate in self.migration.MIGRATIONS[:7]:
                    await migrate(conn)
                await conn.execute(text("INSERT INTO chats(name) VALUES ('Existing chat')"))
                await conn.execute(text("INSERT INTO companies(name,inn_status) VALUES ('Existing company','missing')"))
                await conn.execute(text("""
                    INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                    VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
                """))
                await conn.execute(text('INSERT INTO offers(company_id,message_id) VALUES (1,1)'))
                await conn.execute(text("INSERT INTO terms(offer_id,data) VALUES (1,'{}')"))
                await conn.execute(text("""
                    INSERT INTO history(entity,entity_id,action,data,at)
                    VALUES ('company',1,'manual_vat','{}','2026-11-19')
                """))
                await conn.execute(text("""
                    ALTER TABLE platform_schema_version ADD CONSTRAINT halt_v8 CHECK (version < 8)
                """))

            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 7)
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('company_vat')")))
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('pricing')")))
                self.assertEqual(await conn.scalar(text('SELECT data FROM terms')), '{}')
                await conn.execute(text('ALTER TABLE platform_schema_version DROP CONSTRAINT halt_v8'))

            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM company_vat')), 0)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM pricing')), 0)
                self.assertEqual(await conn.scalar(text('SELECT name FROM companies')), 'Existing company')
                self.assertEqual(await conn.scalar(text('SELECT data FROM terms')), '{}')
                self.assertEqual(await conn.scalar(text('SELECT action FROM history')), 'manual_vat')
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_clean_pricing_vat_schema_matches_sqlite_constraints(self):
        from sqlalchemy.exc import IntegrityError

        setup = (
            "INSERT INTO chats(name) VALUES ('Pricing source')",
            "INSERT INTO companies(name,inn_status) VALUES ('Pricing company','missing')",
            """
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
            """,
            'INSERT INTO offers(company_id,message_id) VALUES (1,1)',
            "INSERT INTO terms(offer_id,data) VALUES (1,'{}')",
            """
                INSERT INTO company_vat(company_id,value,source,date,status,recorded_at) VALUES
                    (1,'20%','Первый источник','2026-11-19','unverified','2026-11-19T10:00'),
                    (1,'10%','Второй источник','2026-11-19','conflict','2026-11-19T11:00')
            """,
            """
                INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES
                    (1,'1.5000','Первая версия','2026-11-19T10:00'),
                    (1,'2.0000','Вторая версия','2026-11-19T11:00')
            """,
        )
        invalid = (
            "INSERT INTO company_vat(company_id,value,source,date,status,recorded_at) VALUES (7,'20%','Source','2026-11-19','unverified','2026-11-19')",
            "INSERT INTO company_vat(company_id,value,source,date,status,recorded_at) VALUES (1,'20%',NULL,'2026-11-19','unverified','2026-11-19')",
            "INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (7,'1','Reason','2026-11-19')",
            "INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (1,NULL,'Reason','2026-11-19')",
            'DELETE FROM terms WHERE id=1',
            'DELETE FROM companies WHERE id=1',
        )
        selects = (
            'SELECT id,company_id,value,source,date,status,recorded_at FROM company_vat ORDER BY id',
            'SELECT id,term_id,markup,reason,recorded_at FROM pricing ORDER BY id',
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement in setup:
                db.execute(statement)
            expected = [db.execute(statement).fetchall() for statement in selects]
            for statement in invalid:
                with self.subTest(backend='SQLite', statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)

        async with self.engine.begin() as conn:
            for statement in setup:
                await conn.execute(text(statement))
            actual = [[tuple(row) for row in (await conn.execute(text(statement))).all()]
                      for statement in selects]
            self.assertEqual(actual, expected)
        for statement in invalid:
            with self.subTest(backend='PostgreSQL', statement=statement), self.assertRaises(IntegrityError):
                async with self.engine.begin() as conn:
                    await conn.execute(text(statement))

    async def test_v8_document_migration_rolls_back_and_preserves_existing_data(self):
        from sqlalchemy.exc import SQLAlchemyError

        schema = 'test_v8_documents_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            async with engine.begin() as conn:
                for migrate in self.migration.MIGRATIONS[:8]:
                    await migrate(conn)
                await conn.execute(text("INSERT INTO chats(name) VALUES ('Existing chat')"))
                await conn.execute(text("INSERT INTO companies(name,inn_status) VALUES ('Existing company','missing')"))
                await conn.execute(text("""
                    INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                    VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
                """))
                await conn.execute(text("""
                    INSERT INTO invoices(company_id,message_id,data,created_at)
                    VALUES (1,1,'{}','2026-11-19')
                """))
                await conn.execute(text("""
                    ALTER TABLE platform_schema_version ADD CONSTRAINT halt_v9 CHECK (version < 9)
                """))

            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 8)
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('documents')")))
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('document_classification')")))
                self.assertEqual(await conn.scalar(text('SELECT message_id FROM invoices')), 1)
                await conn.execute(text('ALTER TABLE platform_schema_version DROP CONSTRAINT halt_v9'))

            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM documents')), 0)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM document_classification')), 0)
                self.assertEqual(await conn.scalar(text('SELECT message_id FROM invoices')), 1)
                self.assertEqual(await conn.scalar(text('SELECT path FROM messages')), 'source.txt')
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_clean_document_schema_matches_sqlite_classification_and_constraints(self):
        from sqlalchemy.exc import IntegrityError

        setup = (
            "INSERT INTO chats(name) VALUES ('Document source')",
            "INSERT INTO companies(name,inn_status) VALUES ('Document company','missing')",
            """
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
            """,
            "INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,'{}','2026-11-19')",
            """
                INSERT INTO documents(message_id,company_id,name,path,sha256) VALUES
                    (1,1,'Карточка','company.pdf','company-hash'),
                    (1,1,'Счёт','invoice.pdf','invoice-hash'),
                    (1,1,'Без классификации','legacy.pdf','legacy-hash')
            """,
            """
                INSERT INTO document_classification(document_id,classification,invoice_id)
                VALUES (1,'company',NULL),(2,'invoice',1)
            """,
        )
        invalid = (
            "INSERT INTO documents(message_id,company_id,name,path,sha256) VALUES (7,1,'Unknown source','bad.pdf','hash')",
            "INSERT INTO documents(message_id,company_id,name,path,sha256) VALUES (1,7,'Unknown company','bad.pdf','hash')",
            "INSERT INTO documents(message_id,company_id,name,path,sha256) VALUES (1,1,'Duplicate path','company.pdf','hash')",
            "INSERT INTO documents(message_id,company_id,name,path,sha256) VALUES (1,1,'Missing hash','bad.pdf',NULL)",
            "INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (7,'company',NULL)",
            "INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (3,'invoice',7)",
            "INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (3,'invoice',NULL)",
            "INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (3,'company',1)",
            "INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (3,'legacy',NULL)",
            "INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (1,'invoice',1)",
            'DELETE FROM documents WHERE id=1',
            'DELETE FROM invoices WHERE id=1',
        )
        selects = (
            'SELECT id,message_id,company_id,name,path,sha256,status FROM documents ORDER BY id',
            'SELECT document_id,classification,invoice_id FROM document_classification ORDER BY document_id',
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement in setup:
                db.execute(statement)
            expected = [db.execute(statement).fetchall() for statement in selects]
            for statement in invalid:
                with self.subTest(backend='SQLite', statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)

        async with self.engine.begin() as conn:
            for statement in setup:
                await conn.execute(text(statement))
            actual = [[tuple(row) for row in (await conn.execute(text(statement))).all()]
                      for statement in selects]
            self.assertEqual(actual, expected)
            self.assertEqual([row[-1] for row in actual[0]], ['unverified'] * 3)
        for statement in invalid:
            with self.subTest(backend='PostgreSQL', statement=statement), self.assertRaises(IntegrityError):
                async with self.engine.begin() as conn:
                    await conn.execute(text(statement))

    async def test_v9_send_migration_rolls_back_and_preserves_existing_data(self):
        from sqlalchemy.exc import SQLAlchemyError

        schema = 'test_v9_sends_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            async with engine.begin() as conn:
                for migrate in self.migration.MIGRATIONS[:9]:
                    await migrate(conn)
                await conn.execute(text("INSERT INTO chats(name) VALUES ('Existing chat')"))
                await conn.execute(text("""
                    INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                    VALUES (1,'2026-11-19','[]','[]','{}','plan-hash','План передачи','2026-11-19')
                """))
                await conn.execute(text("""
                    ALTER TABLE platform_schema_version ADD CONSTRAINT halt_v10 CHECK (version < 10)
                """))

            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 9)
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('sends')")))
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('corrections')")))
                self.assertEqual(await conn.scalar(text('SELECT text FROM blocks')), 'План передачи')
                await conn.execute(text('ALTER TABLE platform_schema_version DROP CONSTRAINT halt_v10'))

            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM sends')), 0)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM corrections')), 0)
                self.assertEqual(await conn.scalar(text('SELECT text FROM blocks')), 'План передачи')
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_v10_queue_migration_rolls_back_and_preserves_chat(self):
        from sqlalchemy.exc import SQLAlchemyError

        schema = 'test_v10_queue_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            async with engine.begin() as conn:
                for migrate in self.migration.MIGRATIONS[:10]:
                    await migrate(conn)
                await conn.execute(text("INSERT INTO chats(name) VALUES ('Existing queue recipient')"))
                await conn.execute(text(
                    'ALTER TABLE platform_schema_version ADD CONSTRAINT halt_v11 CHECK (version < 11)'
                ))
            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 10)
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('tasks')")))
                await conn.execute(text('ALTER TABLE platform_schema_version DROP CONSTRAINT halt_v11'))

            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM tasks')), 0)
                self.assertEqual(await conn.scalar(text('SELECT name FROM chats')), 'Existing queue recipient')
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_clean_send_schema_matches_sqlite_and_preserves_corrections(self):
        from sqlalchemy.exc import IntegrityError

        setup = (
            "INSERT INTO chats(name) VALUES ('Send source')",
            "INSERT INTO companies(name,inn_status) VALUES ('Send company','missing')",
            """
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
            """,
            'INSERT INTO offers(company_id,message_id) VALUES (1,1)',
            "INSERT INTO terms(offer_id,data) VALUES (1,'{}')",
            """
                INSERT INTO documents(message_id,company_id,name,path,sha256)
                VALUES (1,1,'Карточка','company.pdf','company-hash')
            """,
            """
                INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,'2026-11-19','[]','[]','{}','plan-hash','План передачи','2026-11-19')
            """,
            """
                INSERT INTO sends(block_id,term_id,document_id,actual_text,actual_hash,recorded_at,actual_time) VALUES
                    (1,1,NULL,'Передано','text-hash','2026-11-19T10:00','2026-11-19T09:55'),
                    (1,NULL,1,NULL,NULL,'2026-11-19T11:00',NULL),
                    (1,1,NULL,'Повторно передано',NULL,'2026-11-19T12:00',NULL)
            """,
            """
                INSERT INTO corrections(send_id,reason,cancels,recorded_at) VALUES
                    (1,'Правка',0,'2026-11-19T10:05'),
                    (1,'Отмена',1,'2026-11-19T10:10'),
                    (2,'Правка документа',0,'2026-11-19T11:10')
            """,
        )
        invalid = (
            "INSERT INTO sends(block_id,term_id,recorded_at) VALUES (7,1,'2026-11-19')",
            "INSERT INTO sends(block_id,term_id,recorded_at) VALUES (1,7,'2026-11-19')",
            "INSERT INTO sends(block_id,document_id,recorded_at) VALUES (1,7,'2026-11-19')",
            "INSERT INTO sends(block_id,term_id,document_id,recorded_at) VALUES (1,1,1,'2026-11-19')",
            "INSERT INTO sends(block_id,recorded_at) VALUES (1,'2026-11-19')",
            "INSERT INTO sends(block_id,term_id,recorded_at) VALUES (1,1,NULL)",
            "INSERT INTO corrections(send_id,reason,cancels,recorded_at) VALUES (7,'Причина',0,'2026-11-19')",
            "INSERT INTO corrections(send_id,reason,cancels,recorded_at) VALUES (1,'Причина',2,'2026-11-19')",
            "INSERT INTO corrections(send_id,reason,cancels,recorded_at) VALUES (1,NULL,0,'2026-11-19')",
            'DELETE FROM sends WHERE id=1',
            'DELETE FROM blocks WHERE id=1',
        )
        selects = (
            'SELECT id,block_id,term_id,document_id,actual_text,actual_hash,recorded_at,actual_time FROM sends ORDER BY id',
            'SELECT id,send_id,reason,cancels,recorded_at FROM corrections ORDER BY id',
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement in setup:
                db.execute(statement)
            expected = [db.execute(statement).fetchall() for statement in selects]
            for statement in invalid:
                with self.subTest(backend='SQLite', statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)

        async with self.engine.begin() as conn:
            for statement in setup:
                await conn.execute(text(statement))
            actual = [[tuple(row) for row in (await conn.execute(text(statement))).all()]
                      for statement in selects]
            self.assertEqual(actual, expected)
        for statement in invalid:
            with self.subTest(backend='PostgreSQL', statement=statement), self.assertRaises(IntegrityError):
                async with self.engine.begin() as conn:
                    await conn.execute(text(statement))

    async def _seed_offer_projection(self):
        statements = (
            "INSERT INTO chats(name) VALUES ('Projection source')",
            "INSERT INTO companies(name,inn_status) VALUES ('Supplier','missing'),('Other supplier','missing')",
            """
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
            """,
            'INSERT INTO offers(company_id,message_id) VALUES (1,1)',
            "INSERT INTO terms(offer_id,data) VALUES (1,'{}')",
        )
        await self._seed_offer_projection_rows((statement, {}) for statement in statements)

    async def _seed_offer_projection_rows(self, rows):
        rows = list(rows)
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement, params in rows:
                db.execute(statement, params)
            db.commit()
        async with self.engine.begin() as conn:
            for statement, params in rows:
                await conn.execute(text(statement), params)

    async def test_agent_entity_versions_match_sqlite(self):
        await self._seed_offer_projection()
        await self._seed_offer_projection_rows((
            ("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,'{}','2026-11-19')", {}),
            ("INSERT INTO requests(message_id,data) VALUES (1,'{}')", {}),
            ("INSERT INTO documents(message_id,company_id,name,path,sha256) VALUES (1,1,'Doc','doc.pdf','hash')", {}),
        ))
        auth = {'Authorization': 'Bearer ' + KEY}

        async def version(entity, identifier=1, expected=200):
            result = await self.compare('/agent/v1/query', {
                'command': 'entity-version', 'payload': {'entity': entity, 'id': identifier},
            }, auth, expected)
            if expected == 200:
                self.assertEqual(set(result), {'entity', 'id', 'version'})
                self.assertRegex(result['version'], r'^[0-9a-f]{64}$')
                return result['version']
            return None

        entities = ('chat', 'company', 'document', 'request', 'term', 'invoice', 'offer')
        original = {entity: await version(entity) for entity in entities}
        await self._seed_offer_projection_rows((
            ("UPDATE documents SET status='verified' WHERE id=1", {}),
            ("INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (1,'invoice',1)", {}),
            ("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,1,'Reference')", {}),
            ("UPDATE invoices SET data='{\"number\":\"42\"}' WHERE id=1", {}),
            ("UPDATE requests SET data='{\"kind\":\"clarification\"}' WHERE id=1", {}),
            ("INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (1,'0.70','Old','2026-11-19')", {}),
            ("INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (1,'0.40','Latest','2026-11-19')", {}),
            ("INSERT INTO terms(offer_id,data,active,previous_id) VALUES (1,'{}',0,1)", {}),
        ))
        current = {entity: await version(entity) for entity in entities}
        self.assertEqual(current['chat'], original['chat'])
        self.assertTrue(all(current[entity] != original[entity] for entity in entities if entity != 'chat'))
        for entity, identifier in (('company', 100), ('term', True), ('document', 2**63), ('unknown', 1)):
            await version(entity, identifier, expected=422)

    async def test_offer_price_projection_matches_sqlite_history_and_overrides(self):
        from platform_pg_offer_fields import price_info

        await self._seed_offer_projection()
        price = """INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (1,:markup,:reason,'2026-11-19')"""
        history = """
            INSERT INTO history(entity,entity_id,action,data,at)
            VALUES (:entity,:id,:action,:data,'2026-11-19')
        """

        def event(entity, identifier, action, data):
            return history, {'entity': entity, 'id': identifier, 'action': action, 'data': json.dumps(data)}

        first = {'markup': '1.80', 'pricing_reason': 'First reason', 'final_rate': None, 'pricing_source': None}
        latest = {'markup': '0.40', 'pricing_reason': 'Latest reason', 'final_rate': None, 'pricing_source': None}
        priced = {**latest, 'pricing_source': ' User ', 'final_rate': '2.90'}
        for rows, term, result in (
            ([], {'rate': '2.50'}, {'markup': None, 'pricing_reason': None, 'pricing_source': None, 'final_rate': None}),
            ([(price, {'markup': '1.80', 'reason': 'First reason'})], {'rate': '2.50'}, first),
            ([event('pricing', 1, 'set', {'source': 'First source'})], {'rate': '2.50'},
             {**first, 'pricing_source': 'First source', 'final_rate': '4.30'}),
            ([(price, {'markup': '0.40', 'reason': 'Latest reason'}),
              event('pricing', 2, 'set', {'source': 24})], {'rate': '2.50'}, latest),
            ([event('pricing', 2, 'set', {'source': '   '})], {'rate': '2.50'}, latest),
            ([event('pricing', 2, 'set', {'source': ' User '}),
              event('pricing', 2, 'note', {'source': 'Ignored non-set event'}),
              event('pricing', 1, 'set', {'source': 'Ignored older price'})], {'rate': '2.50'}, priced),
            ([event('client_fields', 1, 'edit', {'after': {'final_rate': '3.17'}}),
              event('client_fields', 1, 'review', {'after': {'final_rate': '8.99'}})], {'rate': '2.50'},
             {**priced, 'final_rate': '3.17', 'calculated_final_rate': '2.90', 'final_rate_source': 'пользователь'}),
            ([event('client_fields', 1, 'edit', {'after': {'final_rate': None}})], {},
             {**priced, 'final_rate': None, 'calculated_final_rate': None, 'final_rate_source': 'пользователь'}),
            ([event('client_fields', 1, 'edit', {'after': {}})], {'rate': '2.50'}, priced),
        ):
            with self.subTest(events=rows, term=term):
                if rows:
                    await self._seed_offer_projection_rows(rows)
                with closing(web_core.connect(self.root)) as db:
                    expected = web_core.price_info(db, 1, term)
                async with self.sessions() as db:
                    await self.migration.check_schema(db)
                    self.assertEqual(await price_info(db, 1, term), expected)
                self.assertEqual(expected, result)

    async def test_offer_company_vat_projection_matches_sqlite_manual_order_conflict(self):
        from platform_pg_offer_fields import company_vat

        await self._seed_offer_projection()
        vat = """
            INSERT INTO company_vat(company_id,value,source,date,status,recorded_at)
            VALUES (:company,:value,'Source','2026-11-19',:status,'2026-11-19')
        """
        history = """
            INSERT INTO history(entity,entity_id,action,data,at)
            VALUES (:entity,:id,:action,:data,'2026-11-19')
        """

        def record(company, value, status):
            return vat, {'company': company, 'value': value, 'status': status}

        def event(entity, identifier, action, data):
            return history, {'entity': entity, 'id': identifier, 'action': action, 'data': json.dumps(data)}

        for rows, value_fields, values in (
            ([], {'value': None, 'conflict': False}, []),
            ([record(1, 'НДС 10%', 'unverified'), event('company_vat', 1, 'record', {})],
             {'value': 'НДС 10%', 'conflict': False}, ['НДС 10%']),
            ([record(1, 'НДС 10%', 'verified'), event('company_vat', 2, 'record', {})],
             {'value': 'НДС 10%', 'conflict': False}, ['НДС 10%'] * 2),
            ([record(1, 'НДС 10%', 'conflict'), event('company_vat', 3, 'record', {})],
             {'value': None, 'conflict': True}, ['НДС 10%'] * 3),
            ([event('company', 1, 'manual_vat', {'value': 'не указан'})],
             {'value': None, 'conflict': False, 'manual': True}, ['НДС 10%'] * 3),
            ([record(2, 'Без НДС', 'unverified'), event('company_vat', 4, 'record', {}),
              record(1, 'НДС 5%', 'unverified'), event('company_vat', 5, 'note', {})],
             {'value': None, 'conflict': False, 'manual': True}, ['НДС 10%'] * 3 + ['НДС 5%']),
            ([event('company_vat', 5, 'record', {})],
             {'value': None, 'conflict': True}, ['НДС 10%'] * 3 + ['НДС 5%']),
            ([event('company', 1, 'manual_vat', {'value': 'НДС 7%'})],
             {'value': 'НДС 7%', 'conflict': False, 'manual': True}, ['НДС 10%'] * 3 + ['НДС 5%']),
        ):
            with self.subTest(events=rows):
                if rows:
                    await self._seed_offer_projection_rows(rows)
                with closing(web_core.connect(self.root)) as db:
                    expected = web_core.vat(db, 1)
                async with self.sessions() as db:
                    await self.migration.check_schema(db)
                    actual = await company_vat(db, 1)
                    self.assertEqual(actual, expected)
                records = actual.pop('records')
                self.assertEqual([record['value'] for record in records], values)
                self.assertEqual(actual, value_fields)

    async def test_invoice_projection_matches_sqlite_assets_and_identity_history(self):
        from platform_pg_invoices import invoice_for_term, invoice_matches

        target = {'number': ' Straße А ', 'date': '2026-11-19', 'amount': '2.50', 'currency': 'RUB'}
        other = {'number': 'STRASSE а', 'date': '2026-11-19', 'amount': '2.500', 'currency': 'USD'}
        same_number = {'number': 'strasse а', 'date': '2026-11-20', 'amount': '20'}
        insert_invoice = """
            INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (:company,1,:data,'2026-11-19')
        """
        insert_document = """
            INSERT INTO documents(message_id,company_id,name,path,sha256,status)
            VALUES (1,:company,'Source',:path,'reuse-hash','conflict')
        """
        identified = """
            INSERT INTO history(entity,entity_id,action,data,at) VALUES ('invoice',:id,'identified_as',:data,'2026-11-19')
        """
        seed = [
            ("INSERT INTO chats(name) VALUES ('Invoice projections')", {}),
            ("""INSERT INTO companies(name,inn,inn_status) VALUES
                    ('Target supplier','7707083893','unverified'),('Related supplier','7707083893','conflict'),
                    ('Target supplier','7736050003','verified'),('Invalid supplier','bad','unverified'),
                    ('Other invalid supplier','bad','conflict')""", {}),
            ("""INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Source','source.txt','hash','2026-11-19')""", {}),
            ('INSERT INTO offers(company_id,message_id) VALUES (1,1),(1,1),(2,1)', {}),
            ("INSERT INTO terms(offer_id,data) VALUES (1,'{}'),(1,'{}'),(2,'{}'),(3,'{}')", {}),
            *((insert_invoice, {'company': company, 'data': json.dumps(data)}) for company, data in (
                (1, target), (2, other), (1, same_number), (3, other),
                (1, same_number), (2, same_number), (2, same_number), (2, same_number), (2, same_number),
                (4, same_number), (5, same_number), (4, same_number), (2, {}),
                (2, {'date': target['date'], 'amount': '2.500'}),
            )),
            ("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,1,'Linked'),(3,6,'Active secondary')", {}),
            *((insert_document, {'company': company, 'path': path}) for company, path in (
                (1, 'invoice-target.bin'), (2, 'invoice-related.bin'), (3, 'invoice-file-only.bin'),
            )),
            ("""INSERT INTO document_classification(document_id,classification,invoice_id)
                VALUES (1,'invoice',1),(2,'invoice',2),(3,'invoice',13)""", {}),
            *((identified, {'id': identifier, 'data': json.dumps({'invoice_id': destination})})
              for identifier, destination in ((5, 1), (5, 2), (6, 1), (7, '1'), (8, 1.0), (9, True))),
            ("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('invoice',3,'note',:data,'2026-11-19')""", {'data': json.dumps({'invoice_id': 1})}),
        ]
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement, params in seed:
                db.execute(statement, params)
            db.commit()
        async with self.engine.begin() as conn:
            for statement, params in seed:
                await conn.execute(text(statement), params)

        expected_terms = {1: {'id': 1, **target}, 2: {'id': 1, **target}, 3: None,
                          4: {'id': 6, **same_number}, 99: None}
        expected_matches = {
            1: [{'id': 2, 'reasons': ['number', 'date_amount', 'file_hash']},
                {'id': 3, 'reasons': ['number']}, {'id': 6, 'reasons': ['number']},
                {'id': 7, 'reasons': ['number']}, {'id': 13, 'reasons': ['file_hash']},
                {'id': 14, 'reasons': ['date_amount']}],
            10: [{'id': 12, 'reasons': ['number', 'date_amount']}],
        }
        async with self.sessions() as pg, self.engine.connect() as conn:
            await self.migration.check_schema(pg)
            with closing(web_core.connect(self.root)) as db:
                for identifier, expected in expected_terms.items():
                    self.assertEqual(await invoice_for_term(pg, identifier), web_core.invoice_for_term(db, identifier))
                    self.assertEqual(await invoice_for_term(pg, identifier), expected)
                for identifier, expected in expected_matches.items():
                    self.assertEqual(await invoice_matches(pg, identifier), web_core.invoice_matches(db, identifier))
                    self.assertEqual(await invoice_matches(pg, identifier), expected)
                for identifier in (True, 99, 2**64):
                    with self.assertRaises((ValueError, OverflowError)):
                        web_core.invoice_matches(db, identifier)
                    with self.assertRaises(ValueError):
                        await invoice_matches(pg, identifier)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM invoices')), 14)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM history')), 7)

    async def test_invoice_issues_and_state_hash_match_sqlite_for_each_component(self):
        from platform_pg_invoices import invoice_issues, invoice_state

        await self._seed_offer_projection()
        pg_root = self.root.parent / 'pg-invoice-state'
        pg_root.mkdir()
        original_doc = b'Invoice original'
        original_issue = b'Issue original'
        for root in (self.root, pg_root):
            (root / 'invoice.txt').write_bytes(original_doc)
            (root / 'issue.txt').write_bytes(original_issue)
        (self.root.parent / 'external.txt').write_bytes(original_issue)

        def history(entity, identifier, action, data):
            return ("""
                INSERT INTO history(entity,entity_id,action,data,at)
                VALUES (:entity,:id,:action,:data,'2026-11-19')
            """, {'entity': entity, 'id': identifier, 'action': action, 'data': json.dumps(data)})

        target_issue = {'invoice_id': 1, 'path': 'issue.txt', 'sha256': trading.sha(original_issue), 'reason': 'Unreadable'}
        await self._seed_offer_projection_rows((
            ("""INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (1,1,:data,'2026-11-19'),(1,1,:other_data,'2026-11-19')""",
             {'data': '{"number": "Target"}', 'other_data': '{"number": "Other"}'}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256)
                VALUES (1,1,'Invoice','invoice.txt',:digest)""", {'digest': trading.sha(original_doc)}),
            ("INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (1,'invoice',1)", {}),
            ("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,1,'Invoice link')", {}),
            history('document_issue', None, 'open', target_issue),
            history('document_issue', None, 'open', {**target_issue, 'invoice_id': 2}),
            history('document_issue', None, 'open', {**target_issue, 'reason': 'Resolved'}),
            history('document_issue', 3, 'resolve', {'reason': 'Fixed'}),
            history('document_issue', None, 'open', {'invoice_id': 1, 'reason': 'No file'}),
            history('document_issue', None, 'open', {**target_issue, 'path': '../external.txt'}),
            history('document_issue', None, 'open', {**target_issue, 'sha256': 'incorrect hash'}),
            history('document', 1, 'resolve', {'reason': 'Wrong entity'}),
        ))

        async def compare(label):
            with self.subTest(component=label):
                with closing(web_core.connect(self.root)) as db:
                    expected_issues = web_core.invoice_issues(db, self.root, 1)
                    expected_hash = web_core.invoice_state(db, self.root, 1)
                async with self.sessions() as db:
                    await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                    await self.migration.check_schema(db)
                    self.assertEqual(await invoice_issues(db, pg_root, 1), expected_issues)
                    self.assertEqual(await invoice_state(db, pg_root, 1), expected_hash)
                self.assertRegex(expected_hash, r'^[0-9a-f]{64}$')
                return expected_hash, expected_issues

        baseline, issues = await compare('initial')
        self.assertEqual([(issue['id'], issue['intact']) for issue in issues],
                         [(1, True), (5, False), (6, False), (7, False)])
        self.assertEqual(issues[0]['data'], target_issue)
        await self._seed_offer_projection_rows((
            history('document_issue', None, 'open', {**target_issue, 'invoice_id': 2, 'reason': 'Other invoice'}),
            history('invoice', 1, 'note', {'reason': 'Unhashed metadata'}),
            ('UPDATE terms SET data=:data WHERE id=1', {'data': '{"category": "Unhashed term"}'}),
        ))
        self.assertEqual((await compare('unrelated history and term data'))[0], baseline)

        for name, filename, original in (('document file', 'invoice.txt', original_doc), ('issue file', 'issue.txt', original_issue)):
            try:
                for root in (self.root, pg_root):
                    (root / filename).write_bytes(b'Tampered')
                self.assertNotEqual((await compare(name))[0], baseline)
            finally:
                for root in (self.root, pg_root):
                    (root / filename).write_bytes(original)
            self.assertEqual((await compare(name + ' restored'))[0], baseline)

        for label, rows in (
            ('raw invoice JSON representation', (('UPDATE invoices SET data=:data WHERE id=1', {'data': '{"number":"Target"}'}),)),
            ('document confirmation', (history('document', 1, 'review', {
                'confirmation_kind': 'user', 'confirmation_source': 'Operator', 'reason': 'Verified',
            }),)),
            ('linked offer reason', (('UPDATE invoice_offers SET reason=:reason WHERE offer_id=1', {'reason': 'Edited link'}),)),
            ('resolution of an open issue', (history('document_issue', 1, 'resolve', {'reason': 'Fixed now'}),)),
            ('candidate invoice with same number',
             (('UPDATE invoices SET data=:data WHERE id=2', {'data': '{"number":"TARGET"}'}),)),
        ):
            await self._seed_offer_projection_rows(rows)
            changed, issues = await compare(label)
            self.assertNotEqual(changed, baseline)
            baseline = changed
        self.assertNotIn(1, [issue['id'] for issue in issues])
        async with self.sessions() as db:
            await self.migration.check_schema(db)
            for invalid in (True, 99, 2**64):
                with self.assertRaises(ValueError):
                    await invoice_state(db, pg_root, invalid)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM operations')), 0)

    async def test_full_pg_card_search_matches_sqlite_filters_versions_and_display(self):
        from platform_pg_card_search import search

        day = '2026-11-19'
        pg_root = self.root.parent / 'pg-full-search'
        pg_root.mkdir()
        source_rows = [
            (1, day, 'a.txt', 'Подтверждены строительные материалы', 'shared', 1),
            (2, day, 'b.txt', 'Данные счёта', 'invoice', 1),
            (1, day, 'missing.txt', 'Обновлённый источник', 'shared', 2),
            (1, '2026-11-18', 'past.txt', 'Данные прошлого дня', None, 1),
        ]
        for root in (self.root, pg_root):
            for _, _, path, original, _, _ in source_rows:
                if path != 'missing.txt':
                    (root / path).write_text(original, encoding='utf-8')
            (root / 'invoice.txt').write_bytes(b'Invoice file')
        groups = web_core.product_groups()
        first_group, second_group = groups[0], groups[1]
        normal = {'category': 'строительные материалы', 'rate': '2.50', 'rate_type': 'base',
                  'rate_basis': 'invoice', 'rate_unit': '%', 'duration': 2, 'duration_unit': 'day',
                  'duration_day_type': 'calendar', 'color': 'green', 'color_source': 'operator',
                  'color_date': day, 'groups': [first_group], 'scope_confirmed': True,
                  'vat_classification': {'value': 'НДС 10%'}}
        invoice = {'category': 'Логистика', 'duration': 1, 'duration_text': '1–2 дня',
                   'duration_unit': 'day', 'groups': [second_group], 'color': 'yellow', 'review': True}
        uncertain = {'category': 'любые', 'rate': '1.00', 'groups': [first_group], 'color': 'red'}
        invoice_data = {'number': 'PG-42', 'amount': '2.50', 'currency': 'RUB', 'date': day,
                        'description': 'Оператору нужно сверить назначение'}

        def history(entity, identifier, action, data):
            return ("""INSERT INTO history(entity,entity_id,action,data,at)
                       VALUES (:entity,:id,:action,:data,'2026-11-19T14:15')""",
                    {'entity': entity, 'id': identifier, 'action': action, 'data': json.dumps(data)})

        seed = [
            ("INSERT INTO chats(name,recipient) VALUES ('First chat',0),('Invoice chat',1)", {}),
            ("""INSERT INTO companies(name,inn,inn_status) VALUES ('Zulu','7707083893','verified'),
                 ('Alpha Invoice',NULL,'missing'),('Иные','invalid','unverified')""", {}),
            *(("""INSERT INTO messages(chat_id,date,text,path,sha256,source_id,version,registered_at)
                 VALUES (:chat,:day,:original,:path,:digest,:source_id,:version,'2026-11-19T10:00')""",
               {'chat': chat, 'day': date, 'path': path, 'original': original,
                'digest': trading.sha(original.encode()), 'source_id': source_id, 'version': version})
              for chat, date, path, original, source_id, version in source_rows),
            ('INSERT INTO offers(company_id,message_id) VALUES (1,1),(2,2),(3,3),(1,4),(1,1)', {}),
            *(("INSERT INTO terms(offer_id,data,active) VALUES (:offer,:data,:active)",
               {'offer': number, 'data': json.dumps(term), 'active': int(number != 5)})
              for number, term in enumerate((normal, invoice, uncertain, normal, uncertain), 1)),
            ("""INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (2,2,:data,'2026-11-19'),(2,2,:duplicate,'2026-11-19')""",
             {'data': json.dumps(invoice_data), 'duplicate': json.dumps({'number': 'pg-42'})}),
            ("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (2,1,'Explicit invoice')", {}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                VALUES (2,2,'Invoice copy','invoice.txt',:digest,'verified')""",
             {'digest': trading.sha(b'Invoice file')}),
            ("INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (1,'invoice',1)", {}),
            ("""INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES
                (1,'0.40','Offer evidence','2026-11-19'),(2,'0.00','Invoice evidence','2026-11-19')""", {}),
            ("""INSERT INTO company_vat(company_id,value,source,date,status,recorded_at)
                VALUES (1,'НДС 10%','Agreement','2026-11-19','verified','2026-11-19')""", {}),
            history('chat', 1, 'platform', {'platform': 'telegram'}),
            history('chat', 2, 'platform', {'platform': 'whatsapp'}),
            history('chat', 1, 'visibility', {'hidden': True}),
            history('company', 1, 'identity_decision', {'confirmation_kind': 'user',
                                                       'confirmation_source': 'Operator', 'reason': 'Confirmed'}),
            history('pricing', 1, 'set', {'source': 'Operator'}),
            history('pricing', 2, 'set', {'source': 'Operator'}),
            history('document', 1, 'review', {'confirmation_kind': 'user', 'confirmation_source': 'Operator'}),
            history('term', 3, 'classification', {'groups_changed': True}),
            history('client_fields', 3, 'edit', {'changes': {'subject': None},
                    'after': {'subject': None, 'delivery': 'День в день', 'final_rate': '1.25',
                              'bik': '044525225', 'account': '40702810900000000000'}}),
            history('document_issue', None, 'open', {'invoice_id': 1, 'reason': 'Original missing'}),
        ]
        await self._seed_offer_projection_rows(seed)

        async def compare(filters):
            with closing(web_core.connect(self.root)) as db:
                old = web_core.search(db, self.root, filters)
            async with self.sessions() as db:
                await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                await self.migration.check_schema(db)
                self.assertEqual(await search(db, pg_root, filters), old, filters)
            return old

        original = await compare({'date': day})
        self.assertEqual([item['term_id'] for item in original['items']], [2, 1, 3])
        by_id = {item['term_id']: item for item in original['items']}
        self.assertEqual(by_id[1]['final_rate'], '2.90')
        self.assertEqual(by_id[2]['possible_invoice_matches'], [{'id': 2, 'reasons': ['number']}])
        self.assertTrue(by_id[3]['groups_stale'])
        self.assertIn('source_missing_or_changed', by_id[3]['unknown'])
        self.assertEqual(by_id[2]['source_platform'], 'whatsapp')

        # Preserve exact hash boundaries for the separately saved public text, reviews and comments.
        with closing(web_core.connect(self.root)) as db:
            state = web_core.invoice_state(db, self.root, 1)
        manual_text = by_id[1]['public_text']['text']
        await self._seed_offer_projection_rows((
            history('offer_review', 1, 'accept', {'date': day, 'state_hash': by_id[1]['version'], 'accepted': True}),
            history('offer_review', 2, 'accept', {'date': day, 'state_hash': by_id[2]['version'], 'accepted': True}),
            history('client_comment', 1, 'save', {'date': day, 'text': 'Актуальный комментарий'}),
            history('client_comment', 1, 'save', {'date': '2026-11-18', 'text': 'Прошлый день'}),
            history('public_text', 1, 'save', {'version': by_id[1]['version'], 'text': manual_text, 'reason': 'auto_generated'}),
        ))
        with closing(web_core.connect(self.root)) as db:
            prior = db.execute("SELECT MAX(id) FROM history WHERE entity='public_text'").fetchone()[0]
        await self._seed_offer_projection_rows((
            history('public_text', 1, 'save', {'version': by_id[1]['version'], 'text': manual_text,
                                                'reason': 'unchanged_text', 'previous_revision': prior}),
            history('term', 1, 'classification', {'field': 'vat_classification'}),
            history('client_fields', 1, 'edit', {'changes': {'subject': 'строительные материалы'},
                                                 'after': {'subject': 'строительные материалы'}}),
            history('invoice', 1, 'review', {'state_hash': state}),
        ))
        current = await compare({'date': day})
        cards = {item['term_id']: item for item in current['items']}
        self.assertNotEqual(cards[1]['version'], by_id[1]['version'])
        self.assertTrue(cards[1]['operator_review']['stale'])
        self.assertTrue(cards[1]['public_text']['stale'])
        self.assertTrue(cards[1]['public_text']['generated_signal'])
        self.assertTrue(any('НДС предложения изменено' in warning for warning in cards[1]['public_text']['warnings']))
        self.assertTrue(any('поля для клиента' in warning for warning in cards[1]['public_text']['warnings']))
        self.assertEqual(cards[1]['client_comment']['text'], 'Актуальный комментарий')
        self.assertNotIn('invoice_review', cards[2]['unknown'])
        self.assertIn('invoice_document_review', cards[2]['unknown'])
        for filters in (
            {'source_chat_id': '1'}, {'source_chat_id': 2}, {'source_chat_id': 99},
            {'offer_type': 'invoice', 'q': 'pg-42'}, {'offer_type': 'company', 'q': 'zulu'},
            {'q': '770708'}, {'q': 'absent'}, {'group': first_group}, {'group': [second_group]},
            {'category': 'стромат'}, {'color': 'зелёный'}, {'vat_condition': 'НДС 10%'},
            {'max_duration': '1,5'}, {'min_rate': '3.0', 'max_rate': '10', 'rate_type': 'base', 'rate_basis': 'invoice'},
            {'max_rate': '2.50'}, {'offer_type': 'all'},
        ):
            with self.subTest(filters=filters):
                filtered = await compare({'date': day, **filters})
                for item in filtered['items']:
                    self.assertEqual(item['version'], cards[item['term_id']]['version'])
        self.assertEqual((await compare({'date': '2026-11-18'}))['items'][0]['term_id'], 4)
        self.assertEqual((await compare({'date': '2026-11-17'}))['items'], [])

        from fastapi_search import create_app

        session_token = uuid4().hex
        sessions = {session_token: {'expires': time.time() + 60, 'csrf': 'csrf-test'}}
        self.app = create_app(self.root, 18765, dict(sessions), pg_sessions=self.sessions, source_root=pg_root)
        web.SESSIONS.update(sessions)
        self.addCleanup(web.SESSIONS.pop, session_token, None)
        browser = {'host': '127.0.0.1:18765', 'cookie': f'pg_chat_session={session_token}'}
        self.assertEqual(await self.asgi('/api/session', {}, browser, method='GET'), (200, {
            'authenticated': True, 'csrf': 'csrf-test', 'mode': 'postgres-chats', 'offer_search': True, 'offer_edit': True, 'offer_public_text': True, 'offer_lifecycle': True, 'offer_file_download': True,
            'offer_file_upload': True, 'offer_file_share': True, 'offer_queue': True,
            'offer_prepare': True, 'offer_confirm': True, 'offer_correction': True, 'offer_history': True, 'offer_review': True,
            'offer_common_preview': True,
            'offer_full_edit': True, 'offer_create': True,
        }))
        api_token = 'z' * 43
        await self._seed_offer_projection_rows((
            history('document_share', 1, 'enable', {'term_id': 2, 'token': api_token}),
        ))
        browser_path = f'/api/search?date={day}&offer_type=invoice'
        agent_payload = {'command': 'card-search', 'payload': {'date': day, 'offer_type': 'invoice'}}
        auth = {'Authorization': 'Bearer ' + KEY}
        with patch.dict(os.environ, {'PUBLIC_BASE_URL': 'https://files.example'}):
            conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
            try:
                conn.request('GET', browser_path, headers={'Cookie': f'session={session_token}'})
                res = conn.getresponse()
                expected_browser = (res.status, json.loads(res.read()))
            finally:
                conn.close()
            self.assertEqual(expected_browser[0], 200)
            with patch('fastapi_search.core.connect', side_effect=AssertionError('unexpected SQLite access')):
                status, browser_data = await self.asgi(browser_path, {}, browser, method='GET')
            self.assertEqual((status, browser_data), expected_browser)
            self.assertEqual(browser_data['results'][0]['version'], cards[2]['version'])
            self.assertEqual(browser_data['results'][0]['documents'][0]['share_url'],
                             'https://files.example/public/documents/' + api_token)
            agent_data = await self.compare('/agent/v1/query', agent_payload, auth, 200)
            self.assertEqual(agent_data['items'][0]['version'], cards[2]['version'])
            self.assertNotIn(api_token, json.dumps(agent_data))
            self.assertNotIn('share_url', agent_data['items'][0]['documents'][0])
        self.assertEqual((await self.asgi(browser_path, {}, {'host': browser['host']}, method='GET'))[0], 401)
        self.assertEqual((await self.asgi(browser_path, {}, {**browser, 'host': 'other.example'}, method='GET'))[0], 403)
        self.assertEqual((await self.asgi('/api/search?date=bad', {}, browser, method='GET'))[0], 409)
        invalid_query = {'command': 'card-search', 'payload': {'date': 'bad'}}
        await self.compare('/agent/v1/query', invalid_query, auth, 422)
        await self.compare('/agent/v1/query', agent_payload, {}, 401)
        self.app = create_app(self.root, 18765, dict(sessions), pg_sessions=self.sessions)
        self.assertEqual((await self.asgi(browser_path, {}, browser, method='GET'))[0], 404)
        self.assertEqual((await self.asgi('/agent/v1/query', agent_payload, {'authorization': auth['Authorization']}))[0], 422)


        for filters in ({'date': 'bad'}, {'q': 10}, {'source_chat_id': True}, {'group': [first_group, first_group]},
                        {'offer_type': 'unknown'}, {'vat_condition': 'bad'}, {'min_rate': '-0.01'},
                        {'max_duration': 'NaN'}, {'color': []}):
            payload = {'date': day, **filters}
            with self.subTest(invalid=payload), closing(web_core.connect(self.root)) as old_db:
                with self.assertRaises(ValueError) as old_error:
                    web_core.search(old_db, self.root, payload)
                async with self.sessions() as db:
                    await self.migration.check_schema(db)
                    with self.assertRaises(ValueError) as pg_error:
                        await search(db, pg_root, payload)
                self.assertEqual(str(pg_error.exception), str(old_error.exception))

    async def _configure_card_edit(self, *, pg_sessions=None):
        from fastapi_search import create_app

        await self._seed_offer_projection()
        day = '2026-11-19'
        pg_root = self.root.parent / 'pg-card-edit'
        pg_root.mkdir()
        original = 'Предложение на строительные материалы'
        for root in (self.root, pg_root):
            (root / 'source.txt').write_text(original, encoding='utf-8')
        terms = {'category': 'строительные материалы', 'rate': '2.50', 'rate_unit': '%', 'duration': 2,
                 'duration_unit': 'day', 'duration_day_type': 'calendar', 'scope_confirmed': True}
        await self._seed_offer_projection_rows((
            ('UPDATE messages SET text=:body,sha256=:digest WHERE id=1',
             {'body': original, 'digest': trading.sha(original.encode())}),
            ('UPDATE terms SET data=:data WHERE id=1', {'data': json.dumps(terms)}),
            ("INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (1,'0.40','Evidence','2026-11-19')", {}),
            ("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('pricing',1,'set',:data,'2026-11-19')""", {'data': json.dumps({'source': 'Operator'})}),
        ))
        token = uuid4().hex
        csrf = uuid4().hex
        sessions = {token: {'expires': time.time() + 60, 'csrf': csrf}}
        web.SESSIONS.update(sessions)
        self.addCleanup(web.SESSIONS.pop, token, None)
        self.app = create_app(self.root, 18765, dict(sessions), pg_sessions=pg_sessions or self.sessions, source_root=pg_root)
        browser = {'host': '127.0.0.1:18765', 'origin': 'http://127.0.0.1:18765',
                   'cookie': f'pg_chat_session={token}', 'x-csrf-token': csrf}
        old = {'Origin': f'http://127.0.0.1:{self.server.server_port}',
               'Cookie': f'session={token}', 'X-CSRF-Token': csrf}
        return day, browser, old

    def _card_write_payload(self, item, changes):
        return {'date': item['date'], 'version': item['version'],
                'public_revision': item['public_text']['revision'],
                'comment_revision': item['client_comment']['revision'],
                'review_revision': item['operator_review']['revision'], 'changes': changes}

    async def test_pg_card_edit_matches_sqlite_fields_vat_and_public_text(self):
        day, browser, old = await self._configure_card_edit()
        path = '/api/terms/1/card'

        async def current():
            status, result = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
            self.assertEqual(status, 200)
            return result['results'][0]

        async def compare(payload, status):
            pg = await self.asgi(path, payload, browser)
            self.assertEqual(pg[0], status, pg)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('POST', path, json.dumps(payload), {'Content-Type': 'application/json', **old})
                reply = conn.getresponse()
                self.assertEqual(pg, (reply.status, json.loads(reply.read())))
            return pg[1]

        def event(entity, action, data):
            return ("""INSERT INTO history(entity,entity_id,action,data,at)
                       VALUES (:entity,1,:action,:data,'2026-11-19')""",
                    {'entity': entity, 'action': action, 'data': json.dumps(data)})

        initial = await current()
        self.assertEqual(initial['final_rate'], '2.90')
        await self._seed_offer_projection_rows((
            event('public_text', 'save', {'text': initial['public_text']['text'], 'version': initial['version'],
                                          'reason': 'auto_generated'}),
            event('client_comment', 'save', {'text': 'Comment stays', 'date': day}),
            event('offer_review', 'accept', {'date': day, 'accepted': True, 'state_hash': initial['version']}),
        ))
        item = await current()
        self.assertTrue(item['operator_review']['accepted'])
        payload = self._card_write_payload(item, {'client_fields': {'subject': 'щебень', 'final_rate': '3,05',
                                                                     'delivery': 'Следующий день'},
                                                  'vat_condition': 'НДС 10%'})
        self.assertEqual((await self.asgi(path, payload, {**browser, 'origin': 'https://wrong.invalid'}))[0], 403)
        self.assertEqual((await self.asgi(path, payload, {**browser, 'cookie': ''}))[0], 401)
        self.assertEqual((await self.asgi(path, payload, {**browser, 'x-csrf-token': 'wrong'}))[0], 403)
        status, session = await self.asgi('/api/session', {}, browser, method='GET')
        self.assertEqual(status, 200)
        self.assertTrue(session['offer_edit'])

        self.assertEqual((await self.asgi(path, {**payload, 'changes': {'unexpected_field': 'x'}}, browser))[0], 409)
        for key in ('public_revision', 'comment_revision', 'review_revision'):
            await compare({**payload, key: 10000}, 409)
        for fields in ({'final_rate': '-1'}, {'delivery': 'В течение недели'}, {'subject': ' '}, {}):
            await compare({**payload, 'changes': {'client_fields': fields}}, 409)

        result = (await compare(payload, 200))['item']
        self.assertNotEqual(result['version'], item['version'])
        self.assertEqual(result['client_fields'], {'subject': 'щебень', 'final_rate': '3.05', 'delivery': 'Следующий день'})
        self.assertEqual(result['calculated_final_rate'], '2.90')
        self.assertEqual(result['terms']['rate'], '2.50')
        self.assertEqual(result['markup'], '0.40')
        self.assertEqual(result['vat_condition']['value'], 'НДС 10%')
        self.assertIn('Назначение: щебень', result['public_text']['text'])
        self.assertIn('Цена: 3.05%', result['public_text']['text'])
        self.assertIn('Выдача: Следующий день', result['public_text']['text'])
        self.assertIn('НДС предложения: НДС 10%', result['public_text']['text'])
        self.assertFalse(result['public_text']['stale'])
        self.assertTrue(result['operator_review']['stale'])
        self.assertEqual(result['client_comment']['text'], 'Comment stays')
        await compare(payload, 409)
        self.assertEqual((await compare(self._card_write_payload(result, {'client_fields': {'final_rate': '3,05'}}), 200))['item'], result)

        manual = 'Ручной текст: НДС следует уточнить.'
        await self._seed_offer_projection_rows((
            event('public_text', 'save', {'text': manual, 'version': result['version']}),
        ))
        retained = (await compare(self._card_write_payload(await current(), {
            'client_fields': {'subject': 'аккумуляторные батареи'}, 'vat_condition': 'НДС 20%',
        }), 200))['item']
        self.assertEqual(retained['public_text']['text'], manual)
        self.assertTrue(retained['public_text']['stale'])

        query = 'SELECT entity,entity_id,action,data FROM history ORDER BY id'
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            histories = db.execute(query).fetchall()
        async with self.engine.connect() as conn:
            self.assertEqual([tuple(row) for row in (await conn.execute(text(query))).all()], histories)

    async def test_pg_card_request_type_matches_sqlite_and_never_changes_client_text(self):
        day, browser, old = await self._configure_card_edit()
        path = '/api/terms/1/card'

        async def current():
            status, result = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
            self.assertEqual(status, 200)
            return result['results'][0]

        async def compare(payload, status):
            pg = await self.asgi(path, payload, browser)
            self.assertEqual(pg[0], status, pg)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('POST', path, json.dumps(payload), {'Content-Type': 'application/json', **old})
                reply = conn.getresponse()
                self.assertEqual(pg, (reply.status, json.loads(reply.read())))
            return pg[1]

        item = await current()
        self.assertEqual(item['request_type'], 'receive_payment')
        sent = await compare(self._card_write_payload(item, {'request_type': 'send_payment'}), 200)
        result = sent['item']
        self.assertEqual(result['request_type'], 'send_payment')
        self.assertEqual(result['version'], item['version'])
        self.assertEqual(result['public_text'], item['public_text'])
        self.assertEqual((await current())['request_type'], 'send_payment')
        again = await compare(self._card_write_payload(result, {'request_type': 'send_payment'}), 200)
        self.assertEqual(again['item'], result)
        for bad in ('', None, 'refund', 1):
            await compare(self._card_write_payload(result, {'request_type': bad}), 409)
        back = await compare(self._card_write_payload(result, {'request_type': 'receive_payment'}), 200)
        self.assertEqual(back['item']['request_type'], 'receive_payment')

    async def test_pg_card_edit_rolls_back_both_sections_and_serializes_field_edits(self):
        import platform_pg_card_edit

        default_snapshot = self.engine.execution_options(isolation_level='REPEATABLE READ')
        day, browser, _ = await self._configure_card_edit(pg_sessions=async_sessionmaker(default_snapshot))
        path = '/api/terms/1/card'
        status, search = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
        self.assertEqual(status, 200)
        item = search['results'][0]
        changes = {'client_fields': {'final_rate': '3.00'}, 'vat_condition': 'НДС 20%'}
        body = self._card_write_payload(item, changes)
        self.assertEqual((await self.asgi(path, {**body, 'changes': {**changes, 'vat_condition': 'wrong'}}, browser))[0], 409)
        async with self.engine.begin() as conn:
            await conn.execute(text("""
                ALTER TABLE history ADD CONSTRAINT simulated_card_edit_failure
                CHECK (entity<>'term' OR action<>'classification')
            """))
        self.assertEqual((await self.asgi(path, body, browser))[0], 500)
        self.assertEqual(await self.asgi('/api/search?date=' + day, {}, browser, method='GET'), (200, search))
        async with self.engine.begin() as conn:
            self.assertEqual(await conn.scalar(text("SELECT count(*) FROM history WHERE entity='client_fields'")), 0)
            await conn.execute(text('ALTER TABLE history DROP CONSTRAINT simulated_card_edit_failure'))

        saved = asyncio.Event()
        release = asyncio.Event()
        save_card = platform_pg_card_edit.save_card

        async def hold_first(*args):
            result = await save_card(*args)
            if not saved.is_set():
                saved.set()
                await release.wait()
            return result

        first = self._card_write_payload(item, {'client_fields': {'final_rate': '3.00'}})
        second = self._card_write_payload(item, {'client_fields': {'final_rate': '4.00'}})
        with patch.object(platform_pg_card_edit, 'save_card', side_effect=hold_first):
            first_task = asyncio.create_task(self.asgi(path, first, browser))
            second_task = None
            try:
                await asyncio.wait_for(saved.wait(), 5)
                second_task = asyncio.create_task(self.asgi(path, second, browser))
                await asyncio.wait_for(self._wait_import_lock('%FOR NO KEY UPDATE OF c%'), 5)
            finally:
                release.set()
                results = await asyncio.gather(*(task for task in (first_task, second_task) if task is not None))
        self.assertEqual([status for status, _ in results], [200, 409])
        self.assertEqual(results[0][1]['item']['final_rate'], '3.00')
        async with self.engine.connect() as conn:
            self.assertEqual(await conn.scalar(text("SELECT count(*) FROM history WHERE entity='client_fields'")), 1)

    async def test_pg_card_classification_comment_review_match_sqlite_audit_and_revisions(self):
        day, browser, old = await self._configure_card_edit()
        path = '/api/terms/1/card'

        async def current():
            status, result = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
            self.assertEqual(status, 200)
            return result['results'][0]

        async def compare(payload, status):
            pg = await self.asgi(path, payload, browser)
            self.assertEqual(pg[0], status, pg)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('POST', path, json.dumps(payload), {'Content-Type': 'application/json', **old})
                reply = conn.getresponse()
                self.assertEqual(pg, (reply.status, json.loads(reply.read())))
            return pg[1]

        first = await current()
        auto = first['public_text']['text'].replace('\n', '\r\n')
        await self._seed_offer_projection_rows(((
            """INSERT INTO history(entity,entity_id,action,data,at)
               VALUES ('public_text',1,'save',:data,'2026-11-19')""",
            {'data': json.dumps({'text': auto, 'version': first['version'], 'reason': 'auto_generated'})},
        ),))
        before = await current()
        groups = web_core.product_groups()[:2]
        classification = {'groups': list(reversed(groups)), 'color': 'green', 'groups_changed': True, 'color_changed': True}
        payload = self._card_write_payload(before, {
            'client_fields': {'final_rate': '3,00'}, 'vat_condition': 'НДС 10%',
            'classification': classification, 'client_comment': '  Сохранённый комментарий\nвторая строка  ', 'review': True,
        })
        with patch('trading.now', return_value='2026-11-19T12:00:00'):
            for invalid in ({'review': 1}, {'client_comment': 'X' * 20001},
                            {'classification': {**classification, 'groups': ['Нет в справочнике']}},
                            {'classification': {**classification, 'groups_changed': 1}},
                            {'classification': {**classification, 'color': 'purple'}},
                            {'classification': {**classification, 'extra': True}}):
                await compare({**payload, 'changes': invalid}, 409)
                self.assertEqual(await current(), before)
            card = (await compare(payload, 200))['item']
            self.assertEqual(card['terms']['groups'], groups)
            self.assertEqual(card['terms']['color_source'], 'пользователь')
            self.assertEqual(card['terms']['color_date'], day)
            self.assertEqual(card['vat_condition']['value'], 'НДС 10%')
            self.assertEqual(card['client_comment']['text'], payload['changes']['client_comment'])
            self.assertTrue(card['operator_review']['accepted'])
            self.assertEqual(card['operator_review']['state_hash'], card['version'])
            self.assertIn('Светофор: 🟢 зелёный', card['public_text']['text'])
            self.assertIn('Цена: 3.00%\r\n', card['public_text']['text'])
            self.assertFalse(card['public_text']['stale'])
            await compare(payload, 409)

            blank = {'classification': {'groups': ['Старая метка'], 'color': None,
                                        'groups_changed': False, 'color_changed': False},
                     'client_comment': card['client_comment']['text']}
            self.assertEqual((await compare(self._card_write_payload(card, blank), 200))['item'], card)

            change_groups = {'groups': groups[:1], 'color': None, 'groups_changed': True, 'color_changed': False}
            updated = (await compare(self._card_write_payload(card, {
                'classification': change_groups, 'client_comment': '   ', 'review': False,
            }), 200))['item']
            self.assertEqual(updated['terms']['groups'], groups[:1])
            self.assertEqual(updated['public_text']['text'], card['public_text']['text'])
            self.assertNotEqual(updated['public_text']['revision'], card['public_text']['revision'])
            self.assertFalse(updated['public_text']['stale'])
            self.assertEqual(updated['client_comment']['text'], '')
            self.assertFalse(updated['operator_review']['accepted'])
            self.assertFalse(updated['operator_review']['stale'])
            self.assertEqual(updated['operator_review']['state_hash'], updated['version'])

            stale_review = self._card_write_payload(updated, {'review': False})
            repeated = (await compare(stale_review, 200))['item']
            self.assertEqual(repeated['version'], updated['version'])
            self.assertNotEqual(repeated['operator_review']['revision'], updated['operator_review']['revision'])
            await compare(stale_review, 409)

        query = 'SELECT entity,entity_id,action,data FROM history ORDER BY id'
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            sqlite_history = db.execute(query).fetchall()
        async with self.engine.connect() as conn:
            self.assertEqual([tuple(row) for row in (await conn.execute(text(query))).all()], sqlite_history)
        self.assertEqual([(entity, action) for entity, _, action, _ in sqlite_history], [
            ('pricing', 'set'), ('public_text', 'save'), ('client_fields', 'edit'), ('public_text', 'save'),
            ('term', 'classification'), ('public_text', 'save'), ('term', 'classification'), ('public_text', 'save'),
            ('client_comment', 'save'), ('offer_review', 'accept'),
            ('term', 'classification'), ('public_text', 'save'), ('client_comment', 'save'), ('offer_review', 'revoke'),
            ('offer_review', 'revoke'),
        ])

    async def test_pg_card_group_comment_review_atomic_on_late_review_failure(self):
        day, browser, _ = await self._configure_card_edit()
        path = '/api/terms/1/card'
        status, search = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
        self.assertEqual(status, 200)
        item = search['results'][0]
        body = self._card_write_payload(item, {
            'classification': {'groups': web_core.product_groups()[:1], 'groups_changed': True,
                               'color': 'red', 'color_changed': True},
            'client_comment': 'Rollback comment', 'review': True,
        })
        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE history ADD CONSTRAINT simulated_review_failure CHECK (entity<>'offer_review')"))
        self.assertEqual((await self.asgi(path, body, browser))[0], 500)
        self.assertEqual(await self.asgi('/api/search?date=' + day, {}, browser, method='GET'), (200, search))
        async with self.engine.begin() as conn:
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM history')), 1)
            await conn.execute(text('ALTER TABLE history DROP CONSTRAINT simulated_review_failure'))
        result, saved = await self.asgi(path, body, browser)
        self.assertEqual(result, 200)
        self.assertTrue(saved['item']['operator_review']['accepted'])

    async def test_pg_card_company_edit_matches_sqlite_and_rolls_back_late_validation(self):
        day, browser, legacy = await self._configure_card_edit()
        path = '/api/terms/1/card'
        await self._seed_offer_projection_rows((
            ("UPDATE companies SET inn='7707083893',inn_status='verified' WHERE id=1", {}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                VALUES (1,1,'Документ','metadata.pdf','file-hash','verified'),
                       (1,1,'Спорный','conflict.pdf','file-hash','conflict')""", {}),
        ))

        async def current():
            status, result = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
            self.assertEqual(status, 200)
            return result['results'][0]

        async def compare(payload, status):
            pg = await self.asgi(path, payload, browser)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('POST', path, json.dumps(payload), {'Content-Type': 'application/json', **legacy})
                reply = conn.getresponse()
                self.assertEqual(pg, (reply.status, json.loads(reply.read())))
            self.assertEqual(pg[0], status, pg)
            return pg[1]

        initial = await current()
        changes = {'company': {'name': 'Новое имя', 'inn': '7707083893'}, 'company_vat': 'НДС 10%'}
        invalid = {**changes, 'company_vat': 'bad'}
        with patch.object(trading, 'now', return_value='2026-11-19T15:00:00+00:00'):
            await compare(self._card_write_payload(initial, invalid), 409)
            self.assertEqual(await current(), initial)
            result = (await compare(self._card_write_payload(initial, changes), 200))['item']
            await compare(self._card_write_payload(initial, changes), 409)
            rename = {'company': {'name': 'Повторное имя', 'inn': '7707083893'}}
            await self._seed_offer_projection_rows((("UPDATE documents SET status='verified' WHERE id=1", {}),))
            again = (await compare(self._card_write_payload(await current(), rename), 200))['item']
            self.assertEqual(again['company_documents'][0]['status'], 'unverified')

        self.assertEqual(result['company'], 'Новое имя')
        self.assertEqual(result['inn_status'], 'unverified')
        self.assertEqual(result['company_vat']['value'], 'НДС 10%')
        self.assertEqual([d['status'] for d in result['company_documents']], ['unverified', 'conflict'])
        query = 'SELECT entity,entity_id,action,data FROM history ORDER BY id'
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            histories = db.execute(query).fetchall()
        async with self.engine.connect() as conn:
            self.assertEqual([tuple(row) for row in (await conn.execute(text(query))).all()], histories)

    async def test_pg_card_company_edits_conflict_across_cards_for_one_company(self):
        import platform_pg_card_edit

        day, browser, _ = await self._configure_card_edit()
        await self._seed_offer_projection_rows((
            ('INSERT INTO offers(company_id,message_id) VALUES (1,1)', {}),
            ("INSERT INTO terms(offer_id,data) VALUES (2,'{}')", {}),
        ))
        status, found = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
        self.assertEqual(status, 200)
        first, second = found['results']
        save_card = platform_pg_card_edit.save_card
        saved = asyncio.Event()
        release = asyncio.Event()

        async def hold_first(*args):
            result = await save_card(*args)
            if not saved.is_set():
                saved.set()
                await release.wait()
            return result

        def write(item, value):
            return self.asgi(f"/api/terms/{item['term_id']}/card",
                             self._card_write_payload(item, {'company_vat': value}), browser)

        with patch.object(platform_pg_card_edit, 'save_card', side_effect=hold_first):
            first_task = asyncio.create_task(write(first, 'НДС 10%'))
            second_task = None
            try:
                await asyncio.wait_for(saved.wait(), 5)
                second_task = asyncio.create_task(write(second, 'НДС 20%'))
                await asyncio.wait_for(self._wait_import_lock('%FOR NO KEY UPDATE OF c%'), 5)
            finally:
                release.set()
                results = await asyncio.gather(*(task for task in (first_task, second_task) if task is not None))
        self.assertEqual([status for status, _ in results], [200, 409])
        self.assertEqual(results[0][1]['item']['company_vat']['value'], 'НДС 10%')
        async with self.engine.connect() as conn:
            count = await conn.scalar(text("SELECT count(*) FROM history WHERE action='manual_vat'"))
            self.assertEqual(count, 1)

    async def test_pg_agent_verified_company_retries_after_browser_demotion(self):
        from sqlalchemy.ext.asyncio import AsyncSession

        day, browser, legacy = await self._configure_card_edit()
        inn = '7707083893'
        await self._seed_offer_projection_rows((
            ("UPDATE companies SET inn=:inn,inn_status='verified' WHERE id=1", {'inn': inn}),
        ))
        status, found = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
        self.assertEqual(status, 200)
        card = found['results'][0]
        edit_path = '/api/terms/1/card'
        edit_body = self._card_write_payload(card, {'company': {'name': 'Ручное имя', 'inn': inn}})
        agent = {'command': 'company-create', 'payload': {'company': {
            'name': 'Повторно подтверждено', 'inn': inn, 'inn_status': 'verified',
            'confirmation_kind': 'user', 'confirmation_source': 'Новый документ',
        }}}
        credentials = {'Authorization': 'Bearer ' + KEY, 'Idempotency-Key': 'reconfirm_after_demotion'}
        pg_headers = {k.lower(): value for k, value in credentials.items()}
        insert_checked = asyncio.Event()
        release = asyncio.Event()
        execute = AsyncSession.execute

        async def hold_after_conflict(session, statement, *args, **kwargs):
            result = await execute(session, statement, *args, **kwargs)
            if not insert_checked.is_set() and str(statement).startswith('INSERT INTO companies('):
                insert_checked.set()
                await release.wait()
            return result

        with patch.object(AsyncSession, 'execute', hold_after_conflict):
            agent_task = asyncio.create_task(self.asgi('/agent/v1/execute', agent, pg_headers))
            try:
                await asyncio.wait_for(insert_checked.wait(), 5)
                browser_result = await asyncio.wait_for(self.asgi(edit_path, edit_body, browser), 5)
            finally:
                release.set()
                agent_result = await agent_task
        results = (browser_result, agent_result)
        self.assertEqual([status for status, _ in results], [200, 200], results)
        self.assertEqual(results[0][1]['item']['inn_status'], 'unverified')
        actual = results[1][1]
        self.assertFalse(actual['existing'])
        self.assertNotEqual(actual['company_id'], 1)
        self.assertEqual(await self.asgi('/agent/v1/execute', agent, pg_headers), (200, actual))

        with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
            conn.request('POST', edit_path, json.dumps(edit_body), {'Content-Type': 'application/json', **legacy})
            reply = conn.getresponse()
            self.assertEqual(reply.status, 200, reply.read())
        expected_status, expected = self.legacy('/agent/v1/execute', agent, credentials)
        self.assertEqual(expected_status, 200)
        self.assertFalse(expected['existing'])

        company_columns = 'name,inn,inn_status'
        query = f'SELECT {company_columns} FROM companies ORDER BY id'
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            expected_companies = db.execute(query).fetchall()
        async with self.engine.connect() as conn:
            self.assertEqual([tuple(row) for row in (await conn.execute(text(query))).all()], expected_companies)
            decision = (await conn.execute(text("""
                SELECT entity_id FROM history WHERE entity='company' AND action='identity_decision' ORDER BY id
            """))).scalars().all()
            self.assertEqual(decision, [1, actual['company_id']])

    async def test_pg_card_invoice_fields_and_offer_type_preserve_history(self):
        day, browser, legacy = await self._configure_card_edit()
        path = '/api/terms/1/card'

        async def current():
            status, result = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
            self.assertEqual(status, 200)
            return result['results'][0]

        async def compare(changes, status):
            payload = self._card_write_payload(await current(), changes)
            pg = await self.asgi(path, payload, browser)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('POST', path, json.dumps(payload), {'Content-Type': 'application/json', **legacy})
                reply = conn.getresponse()
                self.assertEqual(pg, (reply.status, json.loads(reply.read())))
            self.assertEqual(pg[0], status, pg)
            return pg[1]

        with patch.object(trading, 'now', return_value='2026-11-19T15:00:00+00:00'):
            await compare({'invoice': {'number': 'no link'}}, 409)
            await compare({'offer_type': 'company'}, 409)
            result = (await compare({'offer_type': 'invoice',
                                     'invoice': {'number': 'A-001', 'amount': '100,500', 'vat': '20%'}}, 200))['item']
            invoice = result['invoice']
            self.assertEqual(invoice['amount'], '100.500')
            self.assertEqual(invoice['number'], 'A-001')

            fixture_invoice = {k: v for k, v in invoice.items() if k != 'id'}
            fixture_invoice['field_provenance'] = {
                'number': {'document_id': 1, 'operator_text': 'A-001'},
                'vat': {'document_id': 1, 'operator_text': '20%'},
            }
            await self._seed_offer_projection_rows((
                ("""INSERT INTO documents(message_id,company_id,name,path,sha256)
                    VALUES (1,1,'Счёт','invoice.pdf','file-hash')""", {}),
                ("INSERT INTO document_classification VALUES (1,'invoice',:id)", {'id': invoice['id']}),
                ('UPDATE invoices SET data=:data WHERE id=:id',
                 {'id': invoice['id'], 'data': trading.canonical(fixture_invoice)}),
                ("""INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                    VALUES (1,:day,:items,'[]','[]','hash','Передача',:day)""",
                 {'day': day, 'items': json.dumps([{'term_id': 1}])}),
            ))
            edited = (await compare({'invoice': {'vat': None, 'due_date': day}}, 200))['item']
            self.assertEqual(edited['invoice']['field_provenance'], {'number': fixture_invoice['field_provenance']['number']})
            self.assertNotIn('vat', edited['invoice'])
            converted = (await compare({'offer_type': 'company', 'invoice': {'subject': 'Ручная правка'}}, 200))['item']
            self.assertIsNone(converted['invoice'])
            self.assertIn('Назначение: Ручная правка', converted['terms']['conditions'])
            self.assertEqual(converted['terms']['amount'], '100.500')
            restored = (await compare({'offer_type': 'invoice'}, 200))['item']
            self.assertEqual(restored['invoice']['id'], invoice['id'])
            self.assertEqual(restored['invoice']['subject'], 'Ручная правка')
            self.assertEqual(restored['documents'][0]['id'], 1)

            await compare({'offer_type': 'company', 'invoice': {'amount': 'invalid'}}, 409)
            self.assertEqual((await current())['offer_type'], 'invoice')

            await self._seed_offer_projection_rows((
                ("INSERT INTO sends(block_id,term_id,recorded_at) VALUES (1,1,:day)", {'day': day}),
            ))
            await compare({'offer_type': 'company'}, 409)

        query = 'SELECT entity,entity_id,action,data FROM history ORDER BY id'
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            histories = db.execute(query).fetchall()
        async with self.engine.connect() as conn:
            self.assertEqual([tuple(row) for row in (await conn.execute(text(query))).all()], histories)
            audit = await conn.scalar(text("SELECT data FROM history WHERE action='invoice_to_company'"))
            self.assertEqual(json.loads(audit)['affected_block_ids'], [1])

    def _manual_offer_payload(self, day, kind):
        return {'operation_id': 'pg_manual_create_' + kind, 'date': day, 'chat_id': 1,
                'offer_type': kind, 'company': {'id': None, 'name': 'Новая компания', 'inn': '7601001509'},
                'company_vat': 'Без НДС', 'source_text': 'Ручной оригинал\n' if kind == 'invoice' else '',
                'source_rate': '10,50', 'markup': '2.00',
                'fields': {'subject': 'стройматериалы', 'final_rate': '12,75', 'delivery': 'Через день',
                           'bik': '044525225', 'account': '40702810000000000000'},
                'vat_condition': 'НДС 10%', 'groups': web_core.product_groups()[:1],
                'color': 'green', 'comment': 'Для клиента',
                'invoice': {'number': '42', 'date': day, 'amount': '1000,00', 'currency': 'RUB',
                            'due_date': None, 'subject': 'стройматериалы', 'vat': None,
                            'description': None} if kind == 'invoice' else None}

    async def test_pg_manual_offer_create_matches_sqlite_and_replays_current_card(self):
        from types import SimpleNamespace

        day, browser, legacy = await self._configure_card_edit()
        path = '/api/offers/create'
        pg_root = self.root.parent / 'pg-card-edit'
        legacy = {**legacy, 'Host': f'127.0.0.1:{self.server.server_port}'}
        for kind in ('company', 'invoice'):
            body = self._manual_offer_payload(day, kind)
            seed = uuid4()
            with patch('trading.uuid', SimpleNamespace(uuid4=lambda: seed)), patch('trading.now', return_value=day):
                expected = self.legacy(path, body, legacy)
                actual = await self.asgi(path, body, browser)
            self.assertEqual(expected[0], 200, expected)
            self.assertEqual(actual, expected)
            item = actual[1]['item']
            self.assertEqual(item['offer_type'], kind)
            self.assertEqual(item['final_rate'], '12.75')
            self.assertEqual(item['client_comment']['text'], 'Для клиента')
            self.assertEqual(item['terms']['groups'], body['groups'])
            self.assertEqual(item['company_vat']['value'], 'Без НДС')
            self.assertFalse(actual[1]['duplicate'])
            self.assertEqual((pg_root / item['source_path']).read_bytes(),
                             (self.root / item['source_path']).read_bytes())
            replay = await self.asgi(path, body, browser)
            self.assertEqual(replay, self.legacy(path, body, legacy))
            self.assertTrue(replay[1]['duplicate'])
            mismatch = {**body, 'comment': 'Другое'}
            self.assertEqual(await self.asgi(path, mismatch, browser), self.legacy(path, mismatch, legacy))
            selected = {**body, 'operation_id': 'pg_manual_selected_' + kind,
                        'company': {'id': item['company_id'], 'name': item['company'], 'inn': item['inn']}}
            seed = uuid4()
            with patch('trading.uuid', SimpleNamespace(uuid4=lambda: seed)), patch('trading.now', return_value=day):
                expected_selected = self.legacy(path, selected, legacy)
                actual_selected = await self.asgi(path, selected, browser)
            self.assertEqual(expected_selected[0], 200, expected_selected)
            self.assertEqual(actual_selected, expected_selected)
            self.assertEqual(actual_selected[1]['item']['company_id'], item['company_id'])
        sql = 'SELECT entity,entity_id,action,data FROM history ORDER BY id'
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            old_history = db.execute(sql).fetchall()
        async with self.engine.connect() as conn:
            self.assertEqual([tuple(row) for row in (await conn.execute(text(sql))).all()], old_history)
        self.assertEqual((await self.asgi(path, body, {**browser, 'x-csrf-token': 'invalid'}))[0], 403)

    async def test_pg_manual_offer_create_rolls_back_file_and_serializes_retries(self):
        from sqlalchemy.ext.asyncio import AsyncSession
        import platform_pg_manual_offer

        day, browser, _ = await self._configure_card_edit()
        path = '/api/offers/create'
        body = self._manual_offer_payload(day, 'invoice')
        root = self.root.parent / 'pg-card-edit'
        before = list(root.rglob('*.txt'))
        tables = ('messages', 'companies', 'offers', 'terms', 'invoices', 'invoice_offers', 'operations')
        async with self.engine.begin() as conn:
            counts = {table: await conn.scalar(text(f'SELECT count(*) FROM {table}')) for table in tables}
            await conn.execute(text("""
                ALTER TABLE history ADD CONSTRAINT deny_manual_comment CHECK (entity <> 'client_comment')
            """))
        self.assertEqual((await self.asgi(path, body, browser))[0], 500)
        self.assertEqual(list(root.rglob('*.txt')), before)
        async with self.engine.begin() as conn:
            for table, count in counts.items():
                self.assertEqual(await conn.scalar(text(f'SELECT count(*) FROM {table}')), count)
            await conn.execute(text('ALTER TABLE history DROP CONSTRAINT deny_manual_comment'))

        first_written = asyncio.Event()
        finish_first = asyncio.Event()
        create = platform_pg_manual_offer.create

        async def hold_first(*args):
            result = await create(*args)
            if not first_written.is_set():
                first_written.set()
                await finish_first.wait()
            return result

        with patch.object(platform_pg_manual_offer, 'create', side_effect=hold_first):
            first = asyncio.create_task(self.asgi(path, body, browser))
            second = None
            try:
                await asyncio.wait_for(first_written.wait(), 5)
                second = asyncio.create_task(self.asgi(path, body, browser))
                await asyncio.wait_for(self._wait_import_lock('SELECT pg_advisory_xact_lock%'), 5)
            finally:
                finish_first.set()
                a, b = await asyncio.gather(first, second)
        self.assertEqual([a[0], b[0]], [200, 200])
        self.assertEqual({**a[1], 'duplicate': True}, b[1])

        commit = AsyncSession.commit

        async def committed_but_no_response(db):
            await commit(db)
            raise OSError('simulated lost commit acknowledgement')

        second_body = {**body, 'operation_id': 'pg_manual_unknown_commit'}
        with patch.object(AsyncSession, 'commit', committed_but_no_response):
            self.assertEqual((await self.asgi(path, second_body, browser))[0], 500)
        status, result = await self.asgi(path, second_body, browser)
        self.assertEqual(status, 200)
        self.assertTrue(result['duplicate'])
        self.assertTrue((root / result['item']['source_path']).is_file())
        self.assertEqual(len(list(root.rglob('*.txt'))), len(before) + 2)

    async def test_pg_public_text_save_matches_sqlite_revision_validation_and_audit(self):
        day, browser, old = await self._configure_card_edit()
        path = '/api/terms/1/public-text'

        async def compare(payload, status):
            pg = await self.asgi(path, payload, browser)
            self.assertEqual(pg[0], status, pg)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('POST', path, json.dumps(payload), {'Content-Type': 'application/json', **old})
                reply = conn.getresponse()
                self.assertEqual(pg, (reply.status, json.loads(reply.read())))
            return pg[1]

        status, search = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
        self.assertEqual(status, 200)
        initial = search['results'][0]
        body = {'date': day, 'version': initial['version'], 'revision': None, 'text': initial['public_text']['text']}
        for invalid in ({'text': ''}, {'text': '   '}, {'text': 'x' * 20001}, {'extra': 'x'},
                        {'date': '2026-02-30'}, {'version': 'stale'}, {'revision': True}, {'revision': 99}):
            await compare({**body, **invalid}, 409)
        self.assertEqual((await self.asgi(path, body, {**browser, 'origin': 'https://wrong.invalid'}))[0], 403)
        self.assertEqual((await self.asgi(path, body, {**browser, 'cookie': ''}))[0], 401)
        self.assertEqual((await self.asgi(path, body, {**browser, 'x-csrf-token': 'wrong'}))[0], 403)
        status, session = await self.asgi('/api/session', {}, browser, method='GET')
        self.assertEqual(status, 200)
        self.assertTrue(session['offer_public_text'])

        first = await compare(body, 200)
        self.assertEqual(first['term_id'], initial['term_id'])
        self.assertEqual(first['version'], initial['version'])
        self.assertTrue(first['generated_signal'])
        self.assertFalse(first['stale'])
        self.assertEqual(first['text'], body['text'])
        await compare(body, 409)
        same = await compare({**body, 'revision': first['revision']}, 200)
        self.assertTrue(same['generated_signal'])
        self.assertNotEqual(same['revision'], first['revision'])
        manual_text = 'Ручной текст\r\nНДС компании: не указан\r\nНДС предложения: НДС 10%'
        manual = await compare({**body, 'revision': same['revision'], 'text': manual_text}, 200)
        self.assertFalse(manual['generated_signal'])
        self.assertEqual(manual['text'], manual_text)
        self.assertEqual(manual['preview'], manual_text)
        self.assertTrue(any('строки НДС' in warning for warning in manual['warnings']))

        query = "SELECT entity_id,action,data FROM history WHERE entity='public_text' ORDER BY id"
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            history = db.execute(query).fetchall()
        async with self.engine.connect() as conn:
            self.assertEqual([tuple(row) for row in (await conn.execute(text(query))).all()], history)
        self.assertEqual([json.loads(row[2]).get('reason') for row in history],
                         ['auto_generated', 'unchanged_text', None])
        self.assertEqual(json.loads(history[1][2])['previous_revision'], first['revision'])

    async def test_pg_public_text_save_and_card_edit_share_lock_and_rollback(self):
        import platform_pg_card_edit

        day, browser, _ = await self._configure_card_edit()
        path = '/api/terms/1/public-text'
        status, search = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
        self.assertEqual(status, 200)
        item = search['results'][0]
        body = {'date': day, 'version': item['version'], 'revision': None, 'text': 'Публичный текст'}
        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE history ADD CONSTRAINT simulated_public_text_failure CHECK (entity<>'public_text')"))
        self.assertEqual((await self.asgi(path, body, browser))[0], 500)
        self.assertEqual(await self.asgi('/api/search?date=' + day, {}, browser, method='GET'), (200, search))
        async with self.engine.begin() as conn:
            await conn.execute(text('ALTER TABLE history DROP CONSTRAINT simulated_public_text_failure'))

        saved = asyncio.Event()
        release = asyncio.Event()
        save_public_text = platform_pg_card_edit.save_public_text

        async def hold_first(*args):
            result = await save_public_text(*args)
            saved.set()
            await release.wait()
            return result

        stale_card = self._card_write_payload(item, {'client_fields': {'final_rate': '4.00'}})
        with patch.object(platform_pg_card_edit, 'save_public_text', side_effect=hold_first):
            first_task = asyncio.create_task(self.asgi(path, body, browser))
            second_task = None
            try:
                await asyncio.wait_for(saved.wait(), 5)
                second_task = asyncio.create_task(self.asgi('/api/terms/1/card', stale_card, browser))
                await asyncio.wait_for(self._wait_import_lock('%FOR NO KEY UPDATE OF c%'), 5)
            finally:
                release.set()
                results = await asyncio.gather(*(task for task in (first_task, second_task) if task is not None))
        self.assertEqual(results[0][0], 200)
        self.assertEqual(results[1], (409, {'error': 'Текст изменился; обновите список'}))
        async with self.engine.connect() as conn:
            self.assertEqual(await conn.scalar(text("SELECT count(*) FROM history WHERE entity='public_text'")), 1)
            self.assertEqual(await conn.scalar(text("SELECT count(*) FROM history WHERE entity='client_fields'")), 0)

    async def test_pg_lifecycle_matches_sqlite_withdrawn_versions_and_audit(self):
        day, browser, old = await self._configure_card_edit()

        async def compare(method, path, payload, status):
            pg = await self.asgi(path, payload, browser, method=method)
            self.assertEqual(pg[0], status, pg)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request(method, path, json.dumps(payload), {'Content-Type': 'application/json', **old})
                reply = conn.getresponse()
                self.assertEqual(pg, (reply.status, json.loads(reply.read())))
            return pg[1]

        def event(entity, identifier, action, data):
            return ("""INSERT INTO history(entity,entity_id,action,data,at)
                       VALUES (:entity,:id,:action,:data,'2026-11-19')""",
                    {'entity': entity, 'id': identifier, 'action': action, 'data': json.dumps(data)})

        withdrawn_path = '/api/withdrawn?date=' + day
        await self._seed_offer_projection_rows((
            ('INSERT INTO offers(company_id,message_id) VALUES (2,1)', {}),
            ("INSERT INTO terms(offer_id,data,active) VALUES (2,'{}',0)", {}),
            ("INSERT INTO terms(offer_id,data,previous_id) VALUES (2,'{}',2)", {}),
            ("""INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (1,1,:data,'2026-11-19')""", {'data': json.dumps({'number': 'Lifecycle invoice'})}),
            ("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,1,'Lifecycle link')", {}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256)
                VALUES (1,1,'Invoice file','file.txt','digest')""", {}),
            ("INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (1,'invoice',1)", {}),
            ("""INSERT INTO company_vat(company_id,value,source,date,status,recorded_at)
                VALUES (1,'НДС 10%','Record','2026-11-19','unverified','2026-11-19')""", {}),
            event('client_fields', 1, 'edit', {'after': {'subject': 'щебень'}, 'changes': {'subject': 'щебень'}}),
            event('client_comment', 1, 'save', {'date': day, 'text': 'Existing comment'}),
            event('offer_review', 1, 'accept', {'date': day, 'accepted': True, 'state_hash': 'stale'}),
        ))
        self.assertEqual((await compare('GET', '/api/withdrawn?date=2026-11-18', {}, 200))['items'], [])
        await compare('GET', '/api/withdrawn', {}, 409)
        await compare('GET', '/api/withdrawn?date=bad', {}, 409)
        self.assertEqual((await self.asgi(withdrawn_path, {}, {**browser, 'cookie': ''}, method='GET'))[0], 401)
        self.assertEqual((await self.asgi(withdrawn_path, {}, {**browser, 'host': 'wrong.invalid'}, method='GET'))[0], 403)
        replaced = (await compare('GET', withdrawn_path, {}, 200))['items'][0]
        self.assertFalse(replaced['reopenable'])
        revisions = {'public_revision': None, 'comment_revision': None, 'review_revision': None}
        self.assertEqual((await compare('POST', '/api/terms/2/lifecycle', {
            'date': day, 'version': replaced['version'], 'action': 'reopen', 'reason': 'Restore', **revisions,
        }, 409))['error'], 'replaced term cannot be reopened')

        active_cards = (await compare('GET', '/api/search?date=' + day, {}, 200))['results']
        initial = next(card for card in active_cards if card['term_id'] == 1)
        await self._seed_offer_projection_rows((
            event('public_text', 1, 'save', {'text': initial['public_text']['text'], 'version': initial['version']}),
        ))
        refreshed = (await compare('GET', '/api/search?date=' + day, {}, 200))['results']
        card = next(item for item in refreshed if item['term_id'] == 1)
        body = {'date': day, 'version': card['version'], 'action': 'withdraw', 'reason': 'Outdated',
                'public_revision': card['public_text']['revision'],
                'comment_revision': card['client_comment']['revision'],
                'review_revision': card['operator_review']['revision']}
        path = '/api/terms/1/lifecycle'
        self.assertEqual((await compare('POST', path, {**body, 'comment_revision': None}, 409))['error'],
                         'Карточка изменилась; обновите список')
        self.assertEqual(await compare('POST', path, body, 200), {'active': False, 'term_id': 1})
        await compare('POST', path, body, 409)
        withdrawn = (await compare('GET', withdrawn_path, {}, 200))['items']
        self.assertEqual([item['term_id'] for item in withdrawn], [2, 1])
        removed = withdrawn[1]
        self.assertTrue(removed['reopenable'])
        self.assertEqual(removed['company'], 'Supplier')
        self.assertEqual(removed['date'], day)
        old_version = removed['version']

        await self._seed_offer_projection_rows((event('unrelated', 1, 'note', {'text': 'Ignore'}),))
        self.assertEqual((await compare('GET', withdrawn_path, {}, 200))['items'][1]['version'], old_version)
        for rows in (
            (event('client_comment', 1, 'save', {'date': day, 'text': 'Updated comment'}),),
            (("UPDATE pricing SET reason='Updated pricing' WHERE term_id=1", {}),),
            (("UPDATE company_vat SET source='Updated source' WHERE company_id=1", {}),),
            (("UPDATE documents SET status='verified' WHERE id=1", {}),),
            (("UPDATE document_classification SET classification='company',invoice_id=NULL WHERE document_id=1", {}),),
        ):
            await self._seed_offer_projection_rows(rows)
            removed = (await compare('GET', withdrawn_path, {}, 200))['items'][1]
            self.assertNotEqual(removed['version'], old_version)
            old_version = removed['version']

        reopen = {'date': day, 'version': removed['version'], 'action': 'reopen', 'reason': 'Restore', **revisions}
        self.assertEqual((await compare('POST', path, {**reopen, 'review_revision': 1}, 409))['error'],
                         'Неверные ревизии снятого предложения')
        self.assertEqual(await compare('POST', path, reopen, 200), {'active': True, 'term_id': 1})
        await compare('POST', path, reopen, 409)
        self.assertEqual([item['term_id'] for item in (await compare('GET', withdrawn_path, {}, 200))['items']], [2])
        self.assertEqual((self.root.parent / 'pg-card-edit' / 'source.txt').read_bytes(), (self.root / 'source.txt').read_bytes())

        query = "SELECT action,data FROM history WHERE entity='term' AND entity_id=1 ORDER BY id"
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            expected = db.execute(query).fetchall()
        async with self.engine.connect() as conn:
            actual = [tuple(row) for row in (await conn.execute(text(query))).all()]
        self.assertEqual(actual, expected)
        self.assertEqual([(action, json.loads(data)) for action, data in actual], [
            ('withdraw', {'new_term_id': None, 'reason': 'Outdated'}),
            ('reopen', {'reason': 'Restore', 'source': 'Пользователь веб-кабинета'}),
        ])

    async def test_pg_lifecycle_shares_card_lock_and_rolls_back_active_flag(self):
        import platform_pg_card_edit

        day, browser, _ = await self._configure_card_edit()
        status, search = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
        self.assertEqual(status, 200)
        card = search['results'][0]
        body = {'date': day, 'version': card['version'], 'action': 'withdraw', 'reason': 'Outdated',
                'public_revision': None, 'comment_revision': None, 'review_revision': None}
        path = '/api/terms/1/lifecycle'
        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE history ADD CONSTRAINT simulated_withdraw_failure CHECK (action<>'withdraw')"))
        self.assertEqual((await self.asgi(path, body, browser))[0], 500)
        self.assertEqual(await self.asgi('/api/search?date=' + day, {}, browser, method='GET'), (200, search))
        self.assertEqual(await self.asgi('/api/withdrawn?date=' + day, {}, browser, method='GET'), (200, {'items': []}))
        async with self.engine.begin() as conn:
            await conn.execute(text('ALTER TABLE history DROP CONSTRAINT simulated_withdraw_failure'))

        saved = asyncio.Event()
        release = asyncio.Event()
        withdraw = platform_pg_card_edit.offer_lifecycle

        async def hold_first(*args):
            result = await withdraw(*args)
            saved.set()
            await release.wait()
            return result

        stale_card = self._card_write_payload(card, {'client_fields': {'final_rate': '4.00'}})
        with patch.object(platform_pg_card_edit, 'offer_lifecycle', side_effect=hold_first):
            first_task = asyncio.create_task(self.asgi(path, body, browser))
            second_task = None
            try:
                await asyncio.wait_for(saved.wait(), 5)
                second_task = asyncio.create_task(self.asgi('/api/terms/1/card', stale_card, browser))
                await asyncio.wait_for(self._wait_import_lock('%FOR NO KEY UPDATE OF c%'), 5)
            finally:
                release.set()
                results = await asyncio.gather(*(task for task in (first_task, second_task) if task is not None))
        self.assertEqual(results[0], (200, {'active': False, 'term_id': 1}))
        self.assertEqual(results[1][0], 409)
        async with self.engine.connect() as conn:
            self.assertEqual(await conn.scalar(text("SELECT count(*) FROM history WHERE entity='term' AND action='withdraw'")), 1)
            self.assertEqual(await conn.scalar(text("SELECT count(*) FROM history WHERE entity='client_fields'")), 0)

    async def test_pg_private_document_download_matches_sqlite_headers_scope_and_integrity(self):
        day, browser, old = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        data = b'Synthetic invoice bytes\x00\xff'
        for root in (self.root, pg_root):
            for filename in ('company.bin', 'invoice.bin', 'bad-link.bin', 'altered.bin'):
                (root / filename).write_bytes(data)
        (self.root.parent / 'outside-file.bin').write_bytes(data)
        digest = trading.sha(data)
        blocks = [
            ("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,'{}',:day),(2,1,'{}',:day)", {'day': day}),
            *(("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                  VALUES (1,1,:name,:path,:hash,:status)""",
               {'name': name, 'path': path, 'hash': sha, 'status': status})
              for name, path, sha, status in (
                  ('Счёт € / 42.pdf', 'company.bin', digest, 'conflict'),
                  ('Счёт компании.pdf', 'invoice.bin', digest, 'unverified'),
                  ('Счёт другой компании.pdf', 'bad-link.bin', digest, 'verified'),
                  ('Отсутствующий.pdf', 'missing.bin', digest, 'verified'),
                  ('Изменённый.pdf', 'altered.bin', 'old-digest', 'verified'),
                  ('За пределами хранилища.pdf', '../outside-file.bin', digest, 'verified'),
              )),
            ("""INSERT INTO document_classification(document_id,classification,invoice_id) VALUES
                 (2,'invoice',1),(3,'invoice',2)""", {}),
        ]
        await self._seed_offer_projection_rows(blocks)

        async def compare(path, status, browser_headers=None, old_headers=None):
            actual_headers = {}
            actual_status, actual = await self.asgi(
                path, {}, browser_headers or browser, method='GET', raw=True, response_headers=actual_headers,
            )
            self.assertEqual(actual_status, status, actual)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('GET', path, headers=old if old_headers is None else old_headers)
                reply = conn.getresponse()
                expected_headers = {key.lower(): value for key, value in reply.getheaders()}
                self.assertEqual((actual_status, actual), (reply.status, reply.read()))
            for key in ('content-type', 'content-disposition', 'content-length', 'x-content-type-options', 'cache-control'):
                self.assertEqual(actual_headers.get(key), expected_headers.get(key), key)
            return actual, actual_headers

        body, headers = await compare('/api/documents/1', 200)
        self.assertEqual(body, data)
        self.assertEqual(headers['content-type'], 'application/octet-stream')
        self.assertTrue(headers['content-disposition'].startswith("attachment; filename*=UTF-8''"))
        self.assertIn('%E2%82%AC%20%2F%20', headers['content-disposition'])
        self.assertEqual(headers['x-content-type-options'], 'nosniff')
        # The route uses the first path segment as the cabinet's existing adapter does.
        self.assertEqual((await compare('/api/documents/2/extra', 200))[0], data)
        for identifier in (3, 4, 5, 6, 'absent', 999):
            with self.subTest(document=identifier):
                await compare(f'/api/documents/{identifier}', 409)
        self.assertEqual((await compare('/api/documents/1', 401, {**browser, 'cookie': ''}, {}))[0],
                         '{"error": "Требуется вход"}'.encode())
        await compare('/api/documents/1', 403, {**browser, 'host': 'wrong.invalid'}, {**old, 'Host': 'wrong.invalid'})

        code, session = await self.asgi('/api/session', {}, browser, method='GET')
        self.assertEqual(code, 200)
        self.assertTrue(session['offer_file_download'])
        async with self.engine.begin() as conn:
            await conn.execute(text('UPDATE platform_schema_version SET version=99'))
        self.assertEqual((await self.asgi('/api/documents/1', {}, browser, method='GET'))[0], 503)

    async def test_pg_document_share_matches_sqlite_and_revokes_public_access(self):
        import secrets

        day, browser, legacy = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        contents = b'%PDF-1 TEST'
        digest = trading.sha(contents)
        for root in (self.root, pg_root):
            (root / 'share.pdf').write_bytes(contents)
            (root / 'conflict.pdf').write_bytes(contents)
        await self._seed_offer_projection_rows((
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status) VALUES
                 (1,1,'Share','share.pdf',:digest,'unverified'),
                 (1,1,'Conflict','conflict.pdf',:digest,'conflict'),
                 (1,2,'Other','other.pdf',:digest,'verified')""", {'digest': digest}),
        ))

        async def compare(term, doc, selected, status):
            path = f'/api/terms/{term}/documents/{doc}/share'
            payload = {'selected': selected}
            result = await self.asgi(path, payload, browser)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('POST', path, json.dumps(payload), {'Content-Type': 'application/json', **legacy})
                reply = conn.getresponse()
                self.assertEqual(result, (reply.status, json.loads(reply.read())))
            self.assertEqual(result[0], status, result)
            return result[1]

        base = 'https://files.example'
        path = '/api/terms/1/documents/1/share'
        self.assertEqual((await self.asgi(path, {'selected': True}, {**browser, 'cookie': ''}))[0], 401)
        self.assertEqual((await self.asgi(path, {'selected': True}, {**browser, 'x-csrf-token': ''}))[0], 403)
        self.assertEqual((await self.asgi(path, {'selected': True}, {**browser, 'host': 'invalid'}))[0], 403)
        old_token, new_token = 'a' * 43, 'b' * 43
        old_url, new_url = '/public/documents/' + old_token, '/public/documents/' + new_token
        host = {'host': 'files.example'}
        with patch.dict(os.environ, {'PUBLIC_BASE_URL': ''}):
            with patch.object(secrets, 'token_urlsafe', return_value=old_token):
                self.assertIsNone((await compare(1, 1, True, 200))['url'])
        with patch.dict(os.environ, {'PUBLIC_BASE_URL': base}):
            self.assertEqual((await compare(1, 1, True, 200))['url'], base + old_url)
            self.assertEqual(await self.asgi(old_url, {}, host, method='GET', raw=True), (200, contents))
            for args in ((1, 2, True), (1, 3, True), (1, 99, False), (99, 1, False), (1, 1, 1)):
                await compare(*args, 409)

            # A relation change blocks reuse, but does not prevent revoking a disappeared file.
            await self._seed_offer_projection_rows((
                ("""INSERT INTO history(entity,entity_id,action,data,at)
                   VALUES ('document',1,'classification','{}','2026-11-19')""", {}),
            ))
            await compare(1, 1, True, 409)
            self.assertEqual((await self.asgi(old_url, {}, host, method='GET'))[0], 404)
            for root in (self.root, pg_root):
                (root / 'share.pdf').unlink()
            await compare(1, 1, False, 200)
            await compare(1, 1, False, 200)
            self.assertEqual((await self.asgi(old_url, {}, host, method='GET'))[0], 404)
            for root in (self.root, pg_root):
                (root / 'share.pdf').write_bytes(contents)
            # Preserve legacy per-variant behavior even after the card was removed.
            await self._seed_offer_projection_rows((("UPDATE terms SET active=0 WHERE id=1", {}),))
            with patch.object(secrets, 'token_urlsafe', return_value=new_token):
                self.assertEqual((await compare(1, 1, True, 200))['url'], base + new_url)
            self.assertEqual(await self.asgi(new_url, {}, host, method='GET', raw=True), (200, contents))
            result = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
            self.assertEqual(result[1]['results'], [])

        query = "SELECT action,data FROM history WHERE entity='document_share' ORDER BY id"
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            expected = db.execute(query).fetchall()
        async with self.engine.connect() as conn:
            self.assertEqual([tuple(row) for row in (await conn.execute(text(query))).all()], expected)
            self.assertEqual([action for action, _ in expected], ['enable', 'disable', 'enable'])

    async def test_pg_document_share_serializes_concurrent_enables_and_revoke(self):
        import platform_pg_documents

        _, browser, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        contents = b'%PDF-1 Concurrent'
        (pg_root / 'repeat.pdf').write_bytes(contents)
        async with self.engine.begin() as conn:
            await conn.execute(text("""
                INSERT INTO documents(message_id,company_id,name,path,sha256)
                VALUES (1,1,'Concurrent','repeat.pdf',:digest)
            """), {'digest': trading.sha(contents)})
        route = '/api/terms/1/documents/1/share'
        completed = asyncio.Event()
        release = asyncio.Event()
        select = platform_pg_documents.set_document_share

        async def hold_first(*args):
            result = await select(*args)
            if not completed.is_set():
                completed.set()
                await release.wait()
            return result

        with patch.dict(os.environ, {'PUBLIC_BASE_URL': 'https://files.example'}):
            with patch.object(platform_pg_documents, 'set_document_share', side_effect=hold_first):
                first = asyncio.create_task(self.asgi(route, {'selected': True}, browser))
                second = None
                try:
                    await asyncio.wait_for(completed.wait(), 5)
                    second = asyncio.create_task(self.asgi(route, {'selected': True}, browser))
                    await asyncio.wait_for(self._wait_import_lock('%FOR NO KEY UPDATE OF c%'), 5)
                finally:
                    release.set()
                    results = await asyncio.gather(*(task for task in (first, second) if task is not None))
            self.assertEqual(results[0], results[1])
            self.assertEqual(results[0][0], 200)
            url = results[0][1]['url'].removeprefix('https://files.example')
            self.assertEqual(await self.asgi(url, {}, {}, method='GET', raw=True), (200, contents))
            self.assertEqual((await self.asgi(route, {'selected': False}, browser))[0], 200)
            self.assertEqual((await self.asgi(url, {}, {}, method='GET'))[0], 404)
        async with self.engine.connect() as conn:
            actions = (await conn.execute(text("""
                SELECT action FROM history WHERE entity='document_share' ORDER BY id
            """))).scalars().all()
            self.assertEqual(actions, ['enable', 'disable'])

    async def test_unversioned_nonempty_schema_is_not_modified(self):
        extra = 'test_unversioned_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {extra}'))
        url = make_url(os.environ['PG_SLICE_TEST_URL'])
        engine = create_async_engine(url, hide_parameters=True, connect_args={'server_settings': {'search_path': extra}})
        try:
            async with engine.begin() as conn:
                await conn.execute(text('CREATE TABLE existing_data (value INTEGER NOT NULL)'))
                await conn.execute(text('INSERT INTO existing_data VALUES (17)'))
            async with engine.connect() as conn:
                with self.assertRaises(self.migration.SchemaError):
                    await self.migration.check_schema(conn)
            with self.assertRaises(self.migration.SchemaError):
                await self.migration.migrate(engine)
            async with engine.connect() as conn:
                self.assertEqual((await conn.execute(text('SELECT value FROM existing_data'))).scalar_one(), 17)
                self.assertIsNone((await conn.execute(text("SELECT to_regclass('platform_schema_version')"))).scalar_one())
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {extra} CASCADE'))

    async def test_migration_does_not_fall_through_search_path(self):
        # The second disposable schema models public without touching shared data.
        empty = 'test_empty_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {empty}'))
        url = make_url(os.environ['PG_SLICE_TEST_URL'])
        engine = create_async_engine(url, hide_parameters=True, connect_args={'server_settings': {'search_path': f'{empty},{self.schema}'}})
        try:
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                self.assertEqual((await conn.execute(text('SELECT count(*) FROM chats'))).scalar_one(), 0)
                version = (await conn.execute(text('SELECT version FROM platform_schema_version'))).scalar_one()
                self.assertEqual(version, self.migration.VERSION)
                owner = (await conn.execute(text("SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.oid=to_regclass('platform_schema_version')"))).scalar_one()
                self.assertEqual(owner, empty)
            async with self.engine.connect() as conn:
                self.assertEqual((await conn.execute(text('SELECT count(*) FROM chats'))).scalar_one(), 0)
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {empty} CASCADE'))

    async def test_startup_and_errors_hide_internal_details(self):
        from sqlalchemy.exc import SQLAlchemyError
        import platform_pg_agent_operations
        async with self.app.router.lifespan_context(self.app):
            pass
        headers = {'authorization': 'Bearer ' + KEY, 'idempotency-key': 'internal_error_001'}
        request = {'command': 'chat', 'payload': {'name': 'Failure'}}
        for error in (SQLAlchemyError('private database details'), RuntimeError('private internal details')):
            with patch.object(platform_pg_agent_operations, 'execute', side_effect=error):
                status, result = await self.asgi('/agent/v1/execute', request, headers)
                self.assertEqual(status, 500)
                self.assertNotIn('private', json.dumps(result))

    async def test_bad_version_table_is_rejected(self):
        async with self.engine.begin() as conn:
            await conn.execute(text('ALTER TABLE platform_schema_version RENAME COLUMN version TO invalid'))
        with self.assertRaises(self.migration.SchemaError):
            async with self.sessions() as session:
                await self.migration.check_schema(session)

    async def test_migration_command_uses_configured_database_and_closes(self):
        from unittest.mock import AsyncMock
        engine = unittest.mock.Mock()
        engine.dispose = AsyncMock()
        with patch('platform_database.database_url', return_value='fake-url'), \
             patch('platform_database.create_database', return_value=(engine, None)) as create, \
             patch.object(self.migration, 'migrate', new_callable=AsyncMock) as migrate:
            await self.migration._main()
        create.assert_called_once_with('fake-url')
        migrate.assert_awaited_once_with(engine)
        engine.dispose.assert_awaited_once()

    async def test_import_preview_matches_sqlite_for_sources_replies_and_invoice(self):
        import platform_pg_api
        import platform_pg_import

        source_root = self.root.parent / 'pg-preview'
        source_root.mkdir()
        self.app = platform_pg_api.create_app(self.sessions, source_root=source_root)
        agent_headers = {'Authorization': 'Bearer ' + KEY}
        source = 'Исходное условие: ставка 8,5% и Текст ответа.'

        for root in (self.root, source_root):
            (root / 'preview-source.txt').write_text(source, encoding='utf-8')
            (root / 'preview-reply.txt').write_text('Ответ', encoding='utf-8')
            (root / 'preview-wrong-chat.txt').write_text('Ответ не из того чата', encoding='utf-8')
            (root / 'preview-no-reply.txt').write_text('Обычное сообщение', encoding='utf-8')

        rows = [
            ('INSERT INTO chats(name) VALUES (:name)', {'name': 'Источник'}),
            ('INSERT INTO chats(name) VALUES (:name)', {'name': 'Другой чат'}),
            ("""
                INSERT INTO companies(name,inn,inn_status) VALUES (:name,:inn,'unverified')
            """, {'name': 'Компания 1', 'inn': '7707083893'}),
            ('INSERT INTO companies(name,inn_status) VALUES (:name,\'missing\')', {'name': 'Компания 2'}),
        ]
        message_sql = """
            INSERT INTO messages(chat_id,date,version,text,path,sha256,reply_block_id,registered_at)
            VALUES (:chat_id,'2026-11-19',1,:original,:path,:digest,:reply,'2026-11-19')
        """
        rows.append((message_sql, {'chat_id': 1, 'original': source, 'path': 'preview-source.txt',
                                   'digest': trading.sha(source.encode()), 'reply': None}))
        rows += [
            ("INSERT INTO offers(company_id,message_id) VALUES (1,1)", {}),
            ("INSERT INTO terms(offer_id,data) VALUES (1,'{}')", {}),
            ("INSERT INTO terms(offer_id,data) VALUES (1,'{}')", {}),
            ("""
                INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (:chat_id,'2026-11-19',:items,'[]','{}','hash','Draft','2026-11-19')
            """, {'chat_id': 1, 'items': '[{"term_id":1}]'}),
            ("""
                INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (2,'2026-11-19','[]','[]','{}','hash','Draft','2026-11-19')
            """, {}),
            ("""
                INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (1,1,'{}','2026-11-19')
            """, {}),
        ]
        for original, path, block_id in (
            ('Ответ', 'preview-reply.txt', 1), ('Ответ не из того чата', 'preview-wrong-chat.txt', 2),
            ('Обычное сообщение', 'preview-no-reply.txt', None),
        ):
            rows.append((message_sql, {'chat_id': 1, 'original': original, 'path': path,
                                       'digest': trading.sha(original.encode()), 'reply': block_id}))

        tables = ('companies', 'messages', 'offers', 'terms', 'requests', 'invoices',
                  'invoice_offers', 'history', 'operations', 'blocks')

        def sqlite_state():
            with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
                return {name: db.execute(f'SELECT * FROM {name} ORDER BY 1').fetchall() for name in tables}

        async def pg_state():
            async with self.engine.connect() as conn:
                return {name: [tuple(row) for row in (await conn.execute(text(f'SELECT * FROM {name} ORDER BY 1')))]
                        for name in tables}

        def source_files(root):
            return {file.relative_to(root): file.read_bytes() for file in root.glob('preview-*.txt')}

        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for statement, params in rows:
                db.execute(statement, params)
            db.commit()
        async with self.engine.begin() as conn:
            for statement, params in rows:
                await conn.execute(text(statement), params)

        async def compare_preview(payload, wanted=200):
            return await self.compare('/agent/v1/query', {'command': 'import-preview', 'payload': payload},
                                      agent_headers, wanted)

        sqlite_before, pg_before = sqlite_state(), await pg_state()
        sqlite_files, pg_files = source_files(self.root), source_files(source_root)
        term = {
            'category': 'Детали',
            'rate': '8,5',
            'field_provenance': {
                'category': {'message_id': 1, 'quote': 'Исходное условие'},
                'rate': {'message_id': 1, 'quote': '8,5%'},
            },
        }
        invoice_offer = {'kind': 'offer', 'company_id': 1, 'invoice_id': 1,
                         'invoice_link_reason': 'Получен от источника', 'terms': [term]}
        verified_offer = {
            'kind': 'offer', 'company': {
                'name': 'Новая подтверждённая компания', 'inn': '7707083893', 'inn_status': 'verified',
                'confirmation_kind': 'user', 'confirmation_source': 'Карточка компании',
            },
            'terms': [{'category': 'Обычный товар'}, {'category': 'Второй товар'}],
        }
        reply = {'kind': 'clarification', 'text': 'Уточнение в ответ', 'term_id': 1}
        payload = {'message_id': 2, 'offers': [invoice_offer, verified_offer], 'requests': [reply]}
        expected = {'preview': True, 'offers': 2, 'terms': 3, 'requests': 1}
        real_preview = platform_pg_import.preview

        async def preview_in_read_snapshot(session, root, data):
            mode = (await session.execute(text(
                "SELECT current_setting('transaction_isolation'), current_setting('transaction_read_only')"
            ))).one()
            self.assertEqual(tuple(mode), ('repeatable read', 'on'))
            return await real_preview(session, root, data)

        with patch.object(platform_pg_import, 'preview', side_effect=preview_in_read_snapshot) as preview:
            self.assertEqual(await compare_preview(payload), expected)
        preview.assert_awaited_once()
        self.assertEqual(await compare_preview({**payload, 'preview': True}), expected)
        self.assertEqual(await compare_preview({'message_id': 2}),
                         {'preview': True, 'offers': 0, 'terms': 0, 'requests': 0})

        normal = {'message_id': 4, 'offers': [{'company_id': 1, 'terms': [{'category': 'Детали'}]}],
                  'requests': [{'text': 'Требование без привязки'}]}
        self.assertEqual(await compare_preview(normal), {'preview': True, 'offers': 1, 'terms': 1, 'requests': 1})

        bad_cases = [
            {'message_id': 1},  # Already imported.
            {'message_id': 3},  # The reply block belongs to the other chat.
            {'message_id': 2, 'offers': {}},
            {'message_id': 2, 'requests': False},
            {**payload, 'preview': 1},
            {**payload, 'preview': False},
            {**payload, 'offers': [{**invoice_offer, 'company_id': 2}]},
            {**payload, 'offers': [{**invoice_offer, 'invoice_id': 99}]},
            {**payload, 'offers': [{**invoice_offer, 'invoice_link_reason': '  '}]},
            {**payload, 'offers': [{key: value for key, value in invoice_offer.items() if key != 'kind'}]},
            {**payload, 'offers': [{**invoice_offer, 'terms': [{**term, 'rate': 'bad'}]}]},
            {**payload, 'offers': [{**invoice_offer, 'terms': [{**term, 'field_provenance': {
                'category': {'message_id': 1, 'quote': 'исходное УСЛОВИЕ'},
            }}]}]},
            {**payload, 'requests': [{**reply, 'block_id': 2}]},
            {**payload, 'requests': [{**reply, 'term_id': 99}]},
            {**payload, 'requests': [{**reply, 'term_id': 2}]},
            {**normal, 'requests': [{**reply, 'block_id': 2}]},
            {**normal, 'requests': [{**reply, 'block_id': 99}]},
            {**payload, 'requests': [{'text': 'Требуется явный вид ответа'}]},
            {**payload, 'requests': [{**reply, 'kind': 'unknown'}]},
        ]
        for invalid in bad_cases:
            with self.subTest(payload=invalid):
                await compare_preview(invalid, 422)

        for root in (self.root, source_root):
            (root / 'preview-source.txt').write_text('Изменённый исходник', encoding='utf-8')
        await compare_preview(payload, 422)
        for root in (self.root, source_root):
            (root / 'preview-source.txt').write_text(source, encoding='utf-8')

        self.assertEqual(sqlite_state(), sqlite_before)
        self.assertEqual(await pg_state(), pg_before)
        self.assertEqual(source_files(self.root), sqlite_files)
        self.assertEqual(source_files(source_root), pg_files)

    async def test_browser_metadata_and_message_match_sqlite(self):
        from fastapi_search import create_app

        source_root = self.root.parent / 'browser-sources'
        source_root.mkdir()
        token = uuid4().hex
        state = {'expires': time.time() + 120, 'csrf': 'fixture'}
        web.SESSIONS[token] = state.copy()
        self.addCleanup(web.SESSIONS.pop, token, None)
        self.app = create_app(self.root, 18765, {token: state}, pg_sessions=self.sessions, source_root=source_root)
        browser = {'host': '127.0.0.1:18765', 'cookie': f'pg_chat_session={token}'}

        original = 'По исходному сообщению\nУсловия: 8,5%'
        digest = trading.sha(original.encode())
        for root in (self.root, source_root):
            (root / 'valid.txt').write_text(original, encoding='utf-8')
            (root / 'bad-file.txt').write_text('Изменённый файл', encoding='utf-8')

        setup = [
            ("INSERT INTO chats(name) VALUES ('Источник А')", {}),
            ("INSERT INTO chats(name) VALUES ('Источник Б')", {}),
        ]
        for platform in ('telegram', 'whatsapp'):
            setup.append(("""
                INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('chat',1,'platform',:data,'2026-11-19')
            """, {'data': json.dumps({'platform': platform})}))
        for chat_id, path, body in (
            (1, 'valid.txt', original),
            (2, 'valid-second.txt', original),
            (1, 'missing.txt', original),
            (2, 'bad-file.txt', original),
            (1, 'bad-db.txt', 'Изменённый текст в БД'),
            (1, '../outside.txt', original),
        ):
            setup.append(("""
                INSERT INTO messages(chat_id,date,time,author,version,text,path,sha256,registered_at)
                VALUES (:chat,'2026-11-19','10:15','Автор',1,:body,:path,:sha,'2026-11-19')
            """, {'chat': chat_id, 'body': body, 'path': path, 'sha': digest}))
        for root in (self.root, source_root):
            for filename in ('valid-second.txt', 'bad-db.txt'):
                (root / filename).write_text(original, encoding='utf-8')
        (source_root.parent / 'outside.txt').write_text(original, encoding='utf-8')

        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=ON')
            for sql, params in setup:
                db.execute(sql, params)
            db.commit()
        async with self.engine.begin() as conn:
            for sql, params in setup:
                await conn.execute(text(sql), params)

        def legacy(path, *, authenticated=True, host=None):
            headers = {'Cookie': f'session={token}'} if authenticated else {}
            if host:
                headers['Host'] = host
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('GET', path, headers=headers)
                result = conn.getresponse()
                return result.status, json.loads(result.read())

        message = {'text': original, 'date': '2026-11-19', 'time': '10:15', 'author': 'Автор'}
        paths = {
            '/api/product-groups': (200, {'groups': web_core.product_groups()}),
            '/api/vat-options': (200, {'values': list(web_core.VAT_VALUES)}),
            '/api/messages/1': (200, {**message, 'id': 1, 'chat': 'Источник А', 'platform': 'whatsapp'}),
            '/api/messages/2': (200, {**message, 'id': 2, 'chat': 'Источник Б', 'platform': None}),
            '/api/messages/3': (409, {'error': 'Исходник отсутствует или изменён'}),
            '/api/messages/4': (409, {'error': 'Исходник отсутствует или изменён'}),
            '/api/messages/5': (409, {'error': 'Исходник отсутствует или изменён'}),
            '/api/messages/6': (409, {'error': 'path outside project root'}),
            '/api/messages/99': (409, {'error': 'messages 99 not found'}),
            '/api/messages/not-an-id': (409, {'error': "invalid literal for int() with base 10: 'not-an-id'"}),
        }
        for path, wanted in paths.items():
            with self.subTest(path=path):
                self.assertEqual(legacy(path), wanted)
                with patch('fastapi_search.core.connect', side_effect=AssertionError('unexpected SQLite access')):
                    self.assertEqual(await self.asgi(path, {}, browser, method='GET'), wanted)
                self.assertEqual(await self.asgi(path, {}, {**browser, 'host': 'invalid.test'}, method='GET'),
                                 legacy(path, host='invalid.test'))
                self.assertEqual(await self.asgi(path, {}, {'host': browser['host']}, method='GET'),
                                 legacy(path, authenticated=False))

        async with self.engine.begin() as conn:
            await conn.execute(text('UPDATE platform_schema_version SET version=99'))
        self.assertEqual((await self.asgi('/api/messages/1', {}, browser, method='GET'))[0], 503)
        self.app = create_app(self.root, 18765, {token: state}, pg_sessions=self.sessions)
        self.assertEqual((await self.asgi('/api/messages/1', {}, browser, method='GET'))[0], 404)

    async def test_postgres_public_download_matches_sqlite_and_validates_current_share(self):
        from fastapi_search import create_app

        source_root = self.root.parent / 'pg-public'
        source_root.mkdir()
        body = b'%PDF-1.4 TEST'
        digest = trading.sha(body)
        name = 'Счёт 1"%;.pdf'
        token = 'q' * 43
        other_token = 'z' * 43
        statement = """
            INSERT INTO history(entity,entity_id,action,data,at)
            VALUES ('document_share',1,:action,:data,'2026-11-19')
        """
        share = {'term_id': 1, 'token': token, 'sha256': digest, 'company_id': 1,
                 'classification': 'invoice', 'invoice_id': 1, 'link_revision': [None, None]}
        setup = (
            ("INSERT INTO chats(name) VALUES ('Public source')", {}),
            ("INSERT INTO companies(name,inn_status) VALUES ('Public company','missing')", {}),
            ("""
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Source','source.txt','source-hash','2026-11-19')
            """, {}),
            ('INSERT INTO offers(company_id,message_id) VALUES (1,1)', {}),
            ("INSERT INTO terms(offer_id,data) VALUES (1,'{}'),(1,'{}')", {}),
            ("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,'{}','2026-11-19')", {}),
            ("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,1,'Reason')", {}),
            ("""
                INSERT INTO documents(message_id,company_id,name,path,sha256)
                VALUES (1,1,:name,'invoice.pdf',:digest)
            """, {'name': name, 'digest': digest}),
            ("INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (1,'invoice',1)", {}),
            (statement, {'action': 'enable', 'data': trading.canonical(share)}),
            (statement, {'action': 'enable', 'data': trading.canonical({**share, 'term_id': 2, 'token': other_token})}),
            (statement, {'action': 'disable', 'data': '{"term_id": 2}'}),
        )
        for root in (self.root, source_root):
            (root / 'invoice.pdf').write_bytes(body)
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            for sql, params in setup:
                db.execute(sql, params)
            db.commit()
        async with self.engine.begin() as conn:
            for sql, params in setup:
                await conn.execute(text(sql), params)

        async def compare_public(value, status):
            path = '/public/documents/' + value
            conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
            headers = {}
            try:
                conn.request('GET', path, headers={'Host': 'files.example'})
                legacy = conn.getresponse()
                old = (legacy.status, legacy.read())
                legacy_headers = {k.lower(): v for k, v in legacy.getheaders()}
            finally:
                conn.close()
            new = await self.asgi(path, {}, {'host': 'files.example'}, method='GET', response_headers=headers, raw=True)
            self.assertEqual(old[0], status)
            self.assertEqual(new[0], status)
            if status == 404:
                self.assertEqual(json.loads(new[1]), {'error': 'Документ недоступен'})
            else:
                self.assertEqual(old[1], body)
                self.assertEqual(new[1], body)
                for key in ('content-type', 'content-disposition', 'content-length', 'x-content-type-options',
                            'cache-control', 'content-security-policy'):
                    self.assertEqual(headers[key], legacy_headers[key], key)

        self.app = create_app(self.root, 18765, pg_sessions=self.sessions)
        self.assertEqual((await self.asgi('/public/documents/' + token, {}, {}, method='GET'))[0], 404)
        self.app = create_app(self.root, 18765, pg_sessions=self.sessions, source_root=source_root)
        for invalid in ('short', 'k' * 43, other_token, token + '/extra'):
            await compare_public(invalid, 404)
        self.assertEqual((await self.asgi('/api/documents/1', {}, {}, method='GET'))[0], 403)
        await compare_public(token, 200)

        numeric_token = '1' * 43
        async with self.engine.begin() as conn:
            await conn.execute(text(statement), {'action': 'enable', 'data': trading.canonical({
                **share, 'term_id': 2, 'token': int(numeric_token),
            })})
        self.assertEqual(
            await self.asgi('/public/documents/' + numeric_token, {}, {'host': 'files.example'}, method='GET'),
            (404, {'error': 'Документ недоступен'}),
        )

        for root in (self.root, source_root):
            (root / 'invoice.pdf').write_bytes(b'tampered')
        await compare_public(token, 404)
        for root in (self.root, source_root):
            (root / 'invoice.pdf').write_bytes(body)
        await compare_public(token, 200)

        invalidations = (
            ("UPDATE documents SET status='conflict' WHERE id=1", "UPDATE documents SET status='verified' WHERE id=1"),
            ("UPDATE invoices SET company_id=2 WHERE id=1", "UPDATE invoices SET company_id=1 WHERE id=1"),
            ('DELETE FROM invoice_offers', "INSERT INTO invoice_offers VALUES (1,1,'Reason')"),
            ("UPDATE documents SET sha256='changed' WHERE id=1", "UPDATE documents SET sha256=:digest WHERE id=1"),
        )
        async def run_both(sql, params=None):
            params = params or {}
            with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
                db.execute(sql, params)
                db.commit()
            async with self.engine.begin() as conn:
                await conn.execute(text(sql), params)

        await run_both("INSERT INTO companies(name,inn_status) VALUES ('Other company','missing')")
        for invalid, restore in invalidations:
            await run_both(invalid)
            await compare_public(token, 404)
            await run_both(restore, {'digest': digest})
            await compare_public(token, 200)

        await run_both("""
            INSERT INTO history(entity,entity_id,action,data,at)
            VALUES ('offer',1,'invoice_relink','{}','2026-11-19')
        """)
        await compare_public(token, 404)

    async def test_card_document_share_decoration_matches_sqlite(self):
        import platform_pg_documents

        token_a = 'a' * 43
        token_b = 'b' * 43
        events = (
            (31, 11, 'enable', 'o' * 43),
            (31, 12, 'enable', token_b),
            (31, 11, 'disable', None),
            (31, 11, 'enable', token_a),
            (32, 11, 'enable', 'd' * 43),
            (32, 11, 'disable', None),
        )
        statement = """
            INSERT INTO history(entity,entity_id,action,data,at)
            VALUES ('document_share',:did,:action,:data,'2026-11-19')
        """
        values = [
            {'did': did, 'action': action,
             'data': trading.canonical({'term_id': term_id, **({'token': token} if token else {})})}
            for did, term_id, action, token in events
        ]
        async with self.engine.begin() as conn:
            await conn.execute(text(statement), values)

        intact = {'id': 31, 'intact': True, 'classification': 'company', 'ready': False}
        broken = {'id': 31, 'intact': False, 'classification': 'invoice', 'ready': False}
        cards = [
            {'term_id': 11, 'version': 'old-a', 'documents': [intact, {**intact, 'id': 32}],
             'company_documents': [dict(intact)]},
            {'term_id': 12, 'version': 'old-b', 'documents': [broken],
             'company_documents': [{**broken, 'id': 99}]},
            {'term_id': 13, 'version': 'old-c', 'documents': [], 'company_documents': []},
        ]
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.row_factory = sqlite3.Row
            db.executemany(statement, values)
            async with self.sessions() as session:
                await platform_pg_documents.decorate_shares(session, [])
                for base in ('https://public.example', '', 'https://localhost'):
                    with self.subTest(public_base=base), patch.dict(os.environ, {'PUBLIC_BASE_URL': base}):
                        old = json.loads(json.dumps(cards))
                        new = json.loads(json.dumps(cards))
                        web_core.decorate_shares(db, old)
                        await platform_pg_documents.decorate_shares(session, new)
                        self.assertEqual(old, new)
                        self.assertEqual(new[0]['version'], 'old-a')
                        self.assertTrue(new[1]['documents'][0]['share_selected'])
                        self.assertFalse(new[0]['documents'][1]['share_selected'])
                        if base == 'https://public.example':
                            self.assertEqual(new[0]['documents'][0]['share_url'], base + '/public/documents/' + token_a)
                            self.assertEqual(new[1]['documents'][0]['share_url'], base + '/public/documents/' + token_b)
                        else:
                            self.assertIsNone(new[0]['documents'][0]['share_url'])
                        self.assertNotIn('share_selected', cards[0]['documents'][0])

    async def test_document_read_projection_matches_sqlite_scope_and_integrity(self):
        import platform_pg_documents

        source_root = self.root.parent / 'document-projection'
        expected_bytes = b'Original document'
        digest = trading.sha(expected_bytes)
        names = ('company', 'legacy', 'invoice', 'invoice-changed', 'invoice-missing',
                 'foreign-invoice', 'outside', 'unreviewed-company', 'other-company')
        for root in (self.root, source_root):
            document_dir = root / 'files'
            document_dir.mkdir(parents=True)
            for name in names:
                if name not in ('outside', 'invoice-missing'):
                    original = b'Changed document' if name == 'invoice-changed' else expected_bytes
                    (document_dir / f'{name}.txt').write_bytes(original)
        (source_root.parent / 'outside-scope.txt').write_bytes(expected_bytes)

        statements = [
            ("INSERT INTO chats(name) VALUES ('Хранилище')", {}),
            ("INSERT INTO companies(name,inn_status) VALUES ('Источник','missing')", {}),
            ("INSERT INTO companies(name,inn_status) VALUES ('Другая компания','missing')", {}),
            ("""
                INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,'2026-11-19',1,'Исходник','example.txt','fixture','2026-11-19')
            """, {}),
        ]
        for company in (1, 1, 2):
            statements.append(("""
                INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (:company_id,1,'{}','2026-11-19')
            """, {'company_id': company}))

        for name in names:
            statements.append(("""
                INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                VALUES (1,:company_id,:name,:path,:digest,:status)
            """, {'company_id': 2 if name == 'other-company' else 1, 'name': name,
                   'path': '../outside-scope.txt' if name == 'outside' else f'files/{name}.txt',
                   'digest': digest, 'status': 'unverified' if name == 'unreviewed-company' else 'verified'}))

        for identifier, classification, invoice in (
            (1, 'company', None), (3, 'invoice', 1), (4, 'invoice', 1), (5, 'invoice', 2),
            (6, 'invoice', 3), (7, 'company', None), (8, 'company', None), (9, 'company', None),
        ):
            statements.append(("""
                INSERT INTO document_classification(document_id,classification,invoice_id)
                VALUES (:identifier,:classification,:invoice)
            """, {'identifier': identifier, 'classification': classification, 'invoice': invoice}))
        for action, when, data in (
            ('upload', '2026-11-18T13:00:00', {'source': 'first'}),
            ('review', '2026-11-18T13:00:00', {'confirmation_kind': 'user', 'confirmation_source': 'earlier'}),
            ('review', '2026-11-17T13:00:00', {'confirmation_kind': 'document_or_external',
                                            'confirmation_source': 'latest by id', 'reason': 'receipt'}),
            ('upload', '2026-11-17T13:00:00', {'source': 'later by id'}),
        ):
            statements.append(("""
                INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('document',1,:action,:data,:when)
            """, {'action': action, 'data': trading.canonical(data), 'when': when}))

        statements.append(("""
            INSERT INTO history(entity,entity_id,action,data,at)
            VALUES ('document_share',1,'enable',:data,'2026-11-18T13:00:00')
        """, {'data': trading.canonical({'term_id': 1, 'token': 'not-in-projection'})}))

        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            for sql, params in statements:
                db.execute(sql, params)
            db.commit()
            cases = [
                (1, None, True, list(range(1, 9))),
                (1, None, False, [1, 2, 7, 8]),
                (1, 1, False, [1, 3, 4, 7, 8]),
                (1, 2, False, [1, 5, 7, 8]),
                (1, 3, False, [1, 6, 7, 8]),
                (2, None, True, [9]),
                (999, None, True, []),
            ]
            expected = [web_core.documents(db, self.root, company, invoice, broad)
                        for company, invoice, broad, _ in cases]
        async with self.engine.begin() as conn:
            for sql, params in statements:
                await conn.execute(text(sql), params)
        async with self.sessions() as session:
            for (company, invoice, broad, ids), legacy in zip(cases, expected, strict=True):
                with self.subTest(company=company, invoice=invoice, broad=broad):
                    actual = await platform_pg_documents.documents(session, source_root, company, invoice, broad)
                    self.assertEqual(actual, legacy)
                    self.assertEqual([item['id'] for item in actual], ids)
        all_first = {item['id']: item for item in expected[0]}
        self.assertEqual(all_first[1]['confirmation'], {
            'kind': 'document_or_external', 'source': 'latest by id', 'reason': 'receipt',
            'at': '2026-11-17T13:00:00',
        })
        self.assertTrue(all_first[1]['uploaded_by_user'])
        self.assertEqual(all_first[1]['uploaded_at'], '2026-11-18T13:00:00')
        self.assertEqual(all_first[2]['confirmation'], {'kind': 'unspecified', 'source': None, 'at': None})
        self.assertEqual(all_first[2]['classification'], 'legacy')
        self.assertNotIn('uploaded_at', all_first[2])
        self.assertEqual([identifier for identifier, item in all_first.items() if item['intact']], [1, 2, 3, 6, 8])
        self.assertEqual([identifier for identifier, item in all_first.items() if item['ready']], [1, 2, 3])
        self.assertNotIn('not-in-projection', json.dumps(expected))

    async def test_search_risk_projection_matches_sqlite_order_and_legacy_facts(self):
        import platform_pg_risks

        source_root = self.root.parent / 'risk-projection'
        source_root.mkdir()
        day = '2026-11-19'
        previous_day = '2026-11-18'
        sql_rows = []
        for name in ('Получатель', 'Источник 1', 'Источник 2'):
            sql_rows.append(('INSERT INTO chats(name) VALUES (:name)', {'name': name}))
        for name, inn, status in (
            ('Alpha', '7707083893', 'verified'), ('ALPHA', 'wrong-inn', 'unverified'),
            ('Alpha', '7707083893', 'unverified'), ('Кирилл', None, 'missing'), ('КИРИЛЛ', None, 'missing'),
        ):
            sql_rows.append((
                'INSERT INTO companies(name,inn,inn_status) VALUES (:name,:inn,:status)',
                {'name': name, 'inn': inn, 'status': status},
            ))
        for number, (chat, date, source_id, version) in enumerate((
            (2, day, 'revised', 1), (2, day, 'revised', 2), (1, day, None, 1), (1, previous_day, None, 1),
            (1, day, None, 1), (3, day, None, 1), (1, day, None, 1), (3, day, None, 1), (1, day, None, 1),
        ), 1):
            path = f'origin-{number}.txt'
            original = f'Оригинал {number}'.encode()
            for root in (self.root, source_root):
                (root / path).write_bytes(original if number != 2 else b'Changed file')
            sql_rows.append(("""
                INSERT INTO messages(chat_id,date,version,text,source_id,path,sha256,registered_at)
                VALUES (:chat,:date,:version,:original,:source_id,:path,:digest,:date)
            """, {'chat': chat, 'date': date, 'version': version, 'original': original.decode(),
                  'source_id': source_id, 'path': path, 'digest': trading.sha(original)}))
        for company, message in ((1, 1), (1, 2), (3, 3), (1, 4), (1, 6), (1, 2), (2, 7), (4, 8), (5, 9)):
            sql_rows.append(('INSERT INTO offers(company_id,message_id) VALUES (:company,:message)',
                             {'company': company, 'message': message}))
        standard = {'category': 'Детали', 'rate': '8.5', 'scope_confirmed': True}
        special = {'category': 'Детали', 'extra': 'нужно отобразить', 'review': True,
                   'field_provenance': {'category': {'message_id': 2, 'quote': 'Оригинал'}}}
        for offer, data, active, prior in (
            (1, special, 1, None), (2, standard, 1, 1), (3, standard, 1, None), (4, standard, 1, None),
            (5, standard, 1, None), (6, standard, 1, None), (7, standard, 1, None), (8, standard, 1, None),
            (9, standard, 1, None), (1, standard, 0, None),
        ):
            sql_rows.append(("""
                INSERT INTO terms(offer_id,data,active,previous_id) VALUES (:offer,:data,:active,:prior)
            """, {'offer': offer, 'data': trading.canonical(data), 'active': active, 'prior': prior}))
        for message, offer in ((6, 5), (2, 6)):
            sql_rows.append(("""
                INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,:message,:data,:day)
            """, {'message': message, 'data': trading.canonical({'number': 'Общий №1'}), 'day': day}))
            sql_rows.append(("""
                INSERT INTO invoice_offers(offer_id,invoice_id,reason)
                VALUES (:offer,(SELECT MAX(id) FROM invoices),'Из источника')
            """, {'offer': offer}))
        sql_rows += [
            ("""
                INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,:day,:items,'[]','[]','fixture','Текст',:day)
            """, {'day': day, 'items': trading.canonical([{'term_id': 1}, {'term_id': 8}])}),
            ('UPDATE messages SET reply_block_id=1 WHERE id=5', {}),
        ]
        for request in ({'kind': 'clarification', 'text': 'Уточнение Alpha'},
                        {'kind': 'negotiation', 'text': 'Уточнение', 'term_id': 2},
                        {'kind': 'negotiation', 'text': 'Без блока', 'block_id': 'invalid'},
                        {'kind': 'mention', 'text': 'КИРИЛЛ'}):
            sql_rows.append(('INSERT INTO requests(message_id,data) VALUES (5,:data)',
                             {'data': trading.canonical(request)}))
        for term in (1, 5, 2):
            sql_rows.append(('INSERT INTO sends(block_id,term_id,recorded_at) VALUES (1,:term,:day)',
                             {'term': term, 'day': day}))
        for send, cancels in ((2, 1), (3, 0)):
            sql_rows.append(("""
                INSERT INTO corrections(send_id,reason,cancels,recorded_at)
                VALUES (:send,'Уточнение',:cancels,:day)
            """, {'send': send, 'cancels': cancels, 'day': day}))
        for entity, identifier, action, data in (
            ('client_fields', 1, 'edit', {'after': {'subject': 'Текст оператора'}}),
            ('offer', 3, 'invoice_to_company', {'previous_invoice_id': 1}),
            ('document_issue', None, 'open', {'invoice_id': 1}),
        ):
            sql_rows.append(("""
                INSERT INTO history(entity,entity_id,action,data,at)
                VALUES (:entity,:identifier,:action,:data,:day)
            """, {'entity': entity, 'identifier': identifier, 'action': action,
                  'data': trading.canonical(data), 'day': day}))
        cases = ((1, day, None), (1, day, 1), (2, day, None), (3, day, None),
                 (1, previous_day, None), (1, '2026-11-20', None))
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as legacy:
            legacy.row_factory = sqlite3.Row
            legacy.execute('PRAGMA foreign_keys=ON')
            for query, params in sql_rows:
                legacy.execute(query, params)
            expected = [{row['term_id']: row['reasons'] for row in trading.plan(
                legacy, chat, date, apply_decisions=False, exclude_block=block, root=self.root
            )} for chat, date, block in cases]
        async with self.engine.begin() as conn:
            for query, params in sql_rows:
                await conn.execute(text(query), params)

        async with self.sessions() as session:
            await session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
            await self.migration.check_schema(session)
            for (chat, date, block), wanted in zip(cases, expected, strict=True):
                with self.subTest(chat=chat, date=date, exclude=block):
                    actual = await platform_pg_risks.reasons(session, source_root, chat, date, exclude_block=block)
                    self.assertEqual(actual, wanted)
                    self.assertEqual(list(actual), list(wanted))
            for chat, date in ((True, day), (99, day), (1, 'yesterday')):
                with self.subTest(invalid_chat=chat, invalid_date=date), self.assertRaises(ValueError):
                    await platform_pg_risks.reasons(session, source_root, chat, date)

        full = expected[0]
        self.assertEqual(full[1], [
            'recipient_source_today', 'already_sent', 'possible_recipient_company_review',
            'company_previously_sent_review', 'possible_identity_conflict_review', 'message_versions_review',
            'terms_review', 'rate_unknown', 'unrendered_fields_review', 'multiple_sources_review',
            'past_recipient_source_review', 'recipient_mention_review', 'negotiation_review',
            'invalid_field_provenance_review', 'client_fields_web_only',
        ])
        self.assertIn('reclassified_invoice_document_review', full[3])
        self.assertIn('possible_invoice_match_review', full[5])
        self.assertIn('recipient_company_invoice_review', full[5])
        self.assertNotIn('already_sent', full[5])
        self.assertIn('identity_review', full[8])
        self.assertNotIn('possible_recipient_company_review', full[8])
        self.assertIn('inactive', full[10])

    async def test_card_final_calculated_price_guard_across_namespaces_and_sqlite(self):
        from fastapi import Request, HTTPException
        from fastapi.responses import JSONResponse
        from fastapi_pg_cards import pg_cards

        day, browser, old = await self._configure_card_edit()
        await self._seed_offer_projection_rows((
            ("INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (1,'-2','Evidence','2026-11-19')", {}),
            ("INSERT INTO history(entity,entity_id,action,data,at) VALUES ('pricing',2,'set',:data,'2026-11-19')", {'data': json.dumps({'source': 'Operator'})}),
        ))
        async def client_access(request: Request):
            if request.headers.get('x-test-staff') != 'yes':
                raise HTTPException(401)
            if request.method == 'POST' and request.headers.get('x-csrf-token') != 'staff':
                raise HTTPException(403)
        async def read_body(request: Request, limit=1000000):
            return await request.json()
        self.app.include_router(pg_cards(
            18765, self.sessions, self.root.parent / 'pg-card-edit',
            session=lambda request: (None, ''), response=lambda status, data: JSONResponse(data, status_code=status),
            read_body=read_body, client_access=client_access,
        ))
        client = {'host': '127.0.0.1:18765', 'x-test-staff': 'yes', 'x-csrf-token': 'staff'}

        async def current():
            status, data = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
            self.assertEqual(status, 200)
            return data['results'][0]

        async def snapshots():
            async with self.engine.connect() as conn:
                terms = list((await conn.execute(text('SELECT id,data FROM terms ORDER BY id'))).all())
                prices = list((await conn.execute(text('SELECT id,term_id,markup,reason FROM pricing ORDER BY id'))).all())
                history = list((await conn.execute(text('SELECT id,entity,entity_id,action,data FROM history ORDER BY id'))).all())
                return terms, prices, history

        def sqlite_request(body):
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('POST', '/api/terms/1/card', json.dumps(body), {'Content-Type': 'application/json', **old})
                reply = conn.getresponse()
                return reply.status, json.loads(reply.read())

        item = await current()
        self.assertEqual(item['markup'], '-2')
        original = await snapshots()
        bad = self._card_write_payload(item, {'source_rate': '1', 'client_fields': {'subject': 'Не сохранять'}, 'client_comment': 'Не сохранять'})
        for path, headers in (('/api/terms/1/card', browser), ('/api/client/v1/trading/terms/1/card', client)):
            with self.subTest(path=path):
                status, result = await self.asgi(path, bad, headers)
                self.assertEqual(status, 409)
                self.assertIn('error', result)
                self.assertEqual(await snapshots(), original)
                self.assertEqual(await current(), item)
        self.assertEqual(sqlite_request(bad)[0], 409)
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM history WHERE entity='client_comment'").fetchone()[0], 0)
            self.assertEqual(json.loads(db.execute('SELECT data FROM terms WHERE id=1').fetchone()[0])['rate'], '2.50')

        # Changing both values is accepted against the final pair; exact zero is valid.
        fixed = self._card_write_payload(item, {'source_rate': '1', 'markup': '-1', 'client_fields': {'final_rate': '8'}})
        pg_status, pg = await self.asgi('/api/client/v1/trading/terms/1/card', fixed, client)
        self.assertEqual(pg_status, 200)
        self.assertEqual(sqlite_request(fixed)[0], 200)
        self.assertEqual(pg['item']['terms']['rate'], '1')
        self.assertEqual(pg['item']['markup'], '-1')
        self.assertEqual(pg['item']['calculated_final_rate'], '0')
        self.assertEqual(pg['item']['final_rate'], '8')

        # A positive manual client price cannot make a negative calculation valid.
        item = await current(); before = await snapshots()
        bad_with_override = self._card_write_payload(item, {'source_rate': '0.5', 'client_fields': {'final_rate': '9'}})
        self.assertEqual((await self.asgi('/api/terms/1/card', bad_with_override, browser))[0], 409)
        self.assertEqual(await snapshots(), before)

        # An unrelated edit must not be blocked by pre-existing inconsistent data.
        async with self.engine.begin() as conn:
            await conn.execute(text("UPDATE terms SET data=:data WHERE id=1"), {'data': trading.canonical({**item['terms'], 'rate': '0.5'})})
        existing = await current()
        unrelated = self._card_write_payload(existing, {'client_comment': 'Раздельная правка'})
        self.assertEqual((await self.asgi('/api/terms/1/card', unrelated, browser))[0], 200)
        # Clearing an existing source rate remains allowed even with a markup.
        cleared = self._card_write_payload(await current(), {'source_rate': None})
        result = await self.asgi('/api/client/v1/trading/terms/1/card', cleared, client)
        self.assertEqual(result[0], 200)
        self.assertNotIn('rate', result[1]['item']['terms'])


    async def test_card_final_price_missing_provenance_and_rate_parity(self):
        day, browser, old = await self._configure_card_edit()
        async def pg_current():
            status, data = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
            self.assertEqual(status, 200)
            return data['results'][0]
        def sqlite_request(method, path, body=None):
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request(method, path, json.dumps(body or {}), {'Content-Type': 'application/json', **old})
                response = conn.getresponse()
                return response.status, json.loads(response.read())
        def sqlite_current():
            status, result = sqlite_request('GET', '/api/search?date=' + day)
            self.assertEqual(status, 200)
            return result['results'][0]
        async def pg_snapshot():
            async with self.engine.connect() as db:
                records = []
                for query in ('SELECT id,data FROM terms ORDER BY id',
                              'SELECT id,term_id,markup,reason FROM pricing ORDER BY id',
                              'SELECT id,entity,entity_id,action,data FROM history ORDER BY id'):
                    records.append(tuple((await db.execute(text(query))).all()))
                return tuple(records)
        def sqlite_snapshot():
            with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
                return tuple(tuple(db.execute(query).fetchall()) for query in (
                    'SELECT id,data FROM terms ORDER BY id',
                    'SELECT id,term_id,markup,reason FROM pricing ORDER BY id',
                    'SELECT id,entity,entity_id,action,data FROM history ORDER BY id',
                ))
        async def both(changes, expected):
            pg_before, sqlite_before = await pg_current(), sqlite_current()
            pg_records, sqlite_records = await pg_snapshot(), sqlite_snapshot()
            pg = await self.asgi('/api/terms/1/card', self._card_write_payload(pg_before, changes), browser)
            sqlite = sqlite_request('POST', '/api/terms/1/card', self._card_write_payload(sqlite_before, changes))
            self.assertEqual((pg[0], sqlite[0]), (expected, expected))
            if expected == 409:
                self.assertEqual(await pg_current(), pg_before)
                self.assertEqual(sqlite_current(), sqlite_before)
                self.assertEqual(await pg_snapshot(), pg_records)
                self.assertEqual(sqlite_snapshot(), sqlite_records)
            else:
                for key in ('terms', 'markup', 'final_rate', 'pricing_source', 'client_fields'):
                    self.assertEqual(pg[1]['item'][key], sqlite[1]['item'][key], key)
            return pg[1]
        # A rate without any markup has no calculated price and can be changed.
        await self._seed_offer_projection_rows((
            ("DELETE FROM history WHERE entity='pricing'", {}),
            ('DELETE FROM pricing', {}),
        ))
        no_markup = (await both({'source_rate': '3'}, 200))['item']
        self.assertIsNone(no_markup['markup'])
        self.assertIsNone(no_markup['final_rate'])
        # No pricing source means there is no calculated price, despite a historical markup row.
        await self._seed_offer_projection_rows((
            ("INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (1,'-5','legacy','2026-11-19')", {}),
        ))
        item = await pg_current()
        self.assertIsNone(item['pricing_source'])
        self.assertIsNone(item['final_rate'])
        self.assertEqual((await both({'source_rate': '1'}, 200))['item']['terms']['rate'], '1')
        # Explicit pricing produces a source and must validate the eventual pair.
        self.assertEqual((await both({'source_rate': '2', 'markup': '-1'}, 200))['item']['final_rate'], '1')
        await both({'source_rate': '0.5', 'client_fields': {'final_rate': '20'}}, 409)
        # Clearing the rate is allowed; a negative markup alone cannot be written without a rate.
        cleared = (await both({'source_rate': None}, 200))['item']
        self.assertNotIn('rate', cleared['terms'])
        await both({'markup': '0'}, 409)
        # Restoring an invalid rate alone is rejected, but a simultaneous correction is valid.
        await both({'source_rate': '0.5'}, 409)
        fixed = (await both({'source_rate': '0.5', 'markup': '-0.5'}, 200))['item']
        self.assertEqual(fixed['final_rate'], '0.0')


    async def test_pg_card_price_and_bank_match_sqlite_source_history_and_sent_guard(self):
        day, browser, old = await self._configure_card_edit()
        path = '/api/terms/1/card'

        async def current():
            status, result = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
            self.assertEqual(status, 200)
            return result['results'][0]

        async def compare(item, changes, status):
            body = self._card_write_payload(item, changes)
            with patch('trading.now', return_value='2026-11-19T15:00:00+00:00'):
                pg = await self.asgi(path, body, browser)
                with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                    conn.request('POST', path, json.dumps(body), {'Content-Type': 'application/json', **old})
                    sqlite = conn.getresponse()
                    self.assertEqual(pg, (sqlite.status, json.loads(sqlite.read())))
            self.assertEqual(pg[0], status, pg)
            return pg[1]

        base = await current()
        proven = {**base['terms'], 'rate_text': '2,50%', 'field_provenance': {
            'rate': {'message_id': 1}, 'rate_text': {'message_id': 1},
            'rate_unit': {'message_id': 1}, 'category': {'message_id': 1, 'quote': 'строительные материалы'},
        }}
        await self._seed_offer_projection_rows((
            ('UPDATE terms SET data=:data WHERE id=1', {'data': trading.canonical(proven)}),
        ))
        base = await current()
        manual = 'Ручной текст для получателя без банковских полей'
        await self._seed_offer_projection_rows((("""
            INSERT INTO history(entity,entity_id,action,data,at)
            VALUES ('public_text',1,'save',:data,'2026-11-19')
        """, {'data': trading.canonical({'version': base['version'], 'text': manual})}),))
        base = await current()
        bank = {'bik': '043601607', 'account': '40702810154400007376'}
        private = (await compare(base, {'client_fields': bank}, 200))['item']
        self.assertEqual(private['bank_key_status'], 'valid')
        self.assertEqual(private['client_fields'], bank)
        self.assertFalse(private['public_text']['stale'])
        self.assertNotEqual(private['public_text']['revision'], base['public_text']['revision'])
        self.assertEqual(private['public_text']['text'], manual)
        self.assertEqual((await compare(private, {'client_fields': bank}, 200))['item'], private)
        for changes in ({'source_rate': 'NaN'}, {'markup': True}, {'markup': 'Infinity'},
                        {'client_fields': {'bik': '1234'}}, {'client_fields': {'account': '1234'}}):
            with self.subTest(changes=changes):
                await compare(private, changes, 409)
                self.assertEqual(await current(), private)

        changed = (await compare(private, {
            'client_fields': {'account': '40702810154400007377'}, 'markup': '-0,25', 'source_rate': '3,25',
        }, 200))['item']
        self.assertEqual(changed['terms']['rate'], '3.25')
        self.assertEqual(changed['terms']['field_provenance'], {'category': proven['field_provenance']['category']})
        self.assertNotIn('rate_text', changed['terms'])
        self.assertEqual(changed['markup'], '-0.25')
        self.assertEqual(changed['final_rate'], '3.00')
        self.assertEqual(changed['bank_key_status'], 'invalid')
        self.assertEqual(changed['public_text']['text'], manual)
        self.assertEqual(changed['public_text']['revision'], private['public_text']['revision'])
        self.assertTrue(changed['public_text']['stale'])
        cleared = (await compare(changed, {'source_rate': None, 'client_fields': {'bik': None, 'account': None}}, 200))['item']
        self.assertNotIn('rate', cleared['terms'])
        self.assertNotIn('rate_unit', cleared['terms'])
        self.assertIsNone(cleared['final_rate'])
        self.assertEqual(cleared['bank_key_status'], 'unchecked')
        self.assertEqual(cleared['client_fields'], {'bik': None, 'account': None})
        self.assertEqual((await compare(cleared, {'source_rate': None}, 200))['item'], cleared)

        # Failed writes may consume sequence IDs in PostgreSQL. Verify identical
        # visible state without relying on unused IDs for later persisted events.
        for changes in ({'source_rate': '0.01', 'markup': '-1'}, {'markup': '1'}):
            await compare(cleared, changes, 409)
            self.assertEqual(await current(), cleared)

        await self._seed_offer_projection_rows((
            ("""
                INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,:day,'[]','[]','[]','fixture','Текст',:day)
            """, {'day': day}),
            ('INSERT INTO sends(block_id,term_id,recorded_at) VALUES (1,1,:day)', {'day': day}),
            ('INSERT INTO corrections(send_id,reason,cancels,recorded_at) VALUES (1,\'Отмена\',1,:day)',
             {'day': day}),
        ))
        sent = await current()
        self.assertEqual(await compare(sent, {'source_rate': '2.00'}, 409), {
            'error': 'Ставку ранее отправленного предложения нельзя менять; требуется новый вариант',
        })
        self.assertEqual((await compare(sent, {'source_rate': None}, 200))['item'], sent)
        self.assertEqual((self.root / 'source.txt').read_bytes(),
                         (self.root.parent / 'pg-card-edit' / 'source.txt').read_bytes())

        queries = ('SELECT entity,entity_id,action,data,at FROM history ORDER BY id',
                   'SELECT id,term_id,markup,reason,recorded_at FROM pricing ORDER BY id',
                   'SELECT text,sha256 FROM messages ORDER BY id')
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            expected = [db.execute(query).fetchall() for query in queries]
        async with self.engine.connect() as conn:
            actual = [[tuple(row) for row in (await conn.execute(text(query))).all()] for query in queries]
        self.assertEqual(actual, expected)

    async def test_cabinet_document_upload_matches_sqlite_scope_files_and_fresh_text(self):
        day, browser, legacy_headers = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        upload_path = '/api/terms/{}/documents'
        await self._seed_offer_projection_rows((
            ("UPDATE companies SET inn='7707083893',inn_status='verified' WHERE id=1", {}),
            ('INSERT INTO offers(company_id,message_id) VALUES (1,1)', {}),
            ("INSERT INTO terms(offer_id,data) VALUES (2,'{}'),(2,'{}')", {}),
            ("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,'{}',:day)", {'day': day}),
            ("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (2,1,'Fixture')", {}),
        ))

        async def cards():
            status, result = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
            self.assertEqual(status, 200, result)
            return result['results']

        before = await cards()
        await self._seed_offer_projection_rows(("""
            INSERT INTO history(entity,entity_id,action,data,at)
            VALUES ('public_text',:id,'save',:public,:day)
        """, {'id': card['term_id'], 'public': trading.canonical({
            'text': f"Текст {card['term_id']}",
            'version': card['version'] if card['term_id'] != 3 else 'outdated',
        }), 'day': day}) for card in before)
        before = await cards()

        def files(*pairs):
            return [{'name': name, 'data': base64.b64encode(content).decode()} for name, content in pairs]

        def legacy_upload(term_id, payload):
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('POST', upload_path.format(term_id), json.dumps(payload),
                             {'Content-Type': 'application/json', **legacy_headers})
                response = conn.getresponse()
                return response.status, json.loads(response.read())

        async def compare_upload(term_id, payload, expected_status):
            with patch('trading.now', return_value='2026-11-19T15:00:00+00:00'):
                pg = await self.asgi(upload_path.format(term_id), payload, browser)
                sqlite = legacy_upload(term_id, payload)
            self.assertEqual(pg[0], expected_status, pg[1])
            self.assertEqual(sqlite[0], expected_status, sqlite[1])
            if expected_status != 200:
                self.assertEqual(pg, sqlite)
                return pg[1]
            self.assertEqual(len(pg[1]['documents']), len(sqlite[1]['documents']))
            for received, old, source in zip(pg[1]['documents'], sqlite[1]['documents'], payload['files'], strict=True):
                pg_path, sqlite_path = received['path'], old['path']
                self.assertEqual(Path(pg_path).parent, Path(sqlite_path).parent)
                self.assertEqual(Path(pg_path).parent, Path('компании/7707083893/документы'))
                self.assertEqual(Path(pg_path).suffix, Path(source['name']).suffix)
                self.assertEqual((pg_root / pg_path).read_bytes(), base64.b64decode(source['data']))
                self.assertEqual((self.root / sqlite_path).read_bytes(), base64.b64decode(source['data']))
            normalized = lambda data: {**data, 'documents': [
                {key: value for key, value in doc.items() if key != 'path'} for doc in data['documents']
            ]}
            self.assertEqual(normalized(pg[1]), normalized(sqlite[1]))
            return pg[1]

        company_body = {'date': day, 'version': before[0]['version'],
                        'files': files(('Паспорт.pdf', b'company data'), ('card.txt', b'company card'))}
        for headers, status in (
            ({**browser, 'origin': 'https://wrong.invalid'}, 403),
            ({**browser, 'cookie': ''}, 401),
            ({**browser, 'x-csrf-token': 'wrong'}, 403),
        ):
            self.assertEqual((await self.asgi(upload_path.format(1), company_body, headers))[0], status)
        for override in (
            {'version': 'stale'}, {'version': 10}, {'date': 'not-a-date'},
            {'files': []}, {'files': files(('../out.pdf', b'x'))},
            {'files': [{'name': 'invalid.txt', 'data': '%?'}]},
            {'files': files(('empty.txt', b''))}, {'files': files(('name.' + 'x' * 32, b'x'))},
            {'files': files(*[(f'{index}.txt', b'x') for index in range(11)])},
        ):
            with self.subTest(override=override):
                await compare_upload(1, {**company_body, **override}, 409)
        self.assertEqual(await cards(), before)
        company_upload = await compare_upload(1, company_body, 200)
        after_company = await cards()
        self.assertEqual(after_company[0]['version'], company_upload['version'])
        for old, new in zip(before[:2], after_company[:2], strict=True):
            self.assertEqual(old['public_text']['text'], new['public_text']['text'])
            self.assertNotEqual(old['public_text']['revision'], new['public_text']['revision'])
            self.assertFalse(new['public_text']['stale'])
        self.assertEqual(before[2]['public_text']['revision'], after_company[2]['public_text']['revision'])
        self.assertTrue(after_company[2]['public_text']['stale'])
        await compare_upload(1, company_body, 409)

        invoice_body = {'date': day, 'version': after_company[1]['version'],
                        'files': files(('Счёт.pdf', b'invoice data'))}
        invoice_upload = await compare_upload(2, invoice_body, 200)
        after_invoice = await cards()
        self.assertEqual(after_invoice[1]['version'], invoice_upload['version'])
        self.assertEqual([item['classification'] for item in after_invoice[1]['documents']],
                         ['company', 'company', 'invoice'])
        self.assertEqual([item['classification'] for item in after_invoice[0]['documents']],
                         ['company', 'company'])
        self.assertEqual(after_invoice[1]['documents'][-1]['invoice_id'], 1)
        self.assertEqual(after_invoice[1]['documents'][-1]['uploaded_at'], '2026-11-19T15:00:00+00:00')
        self.assertFalse(after_invoice[1]['documents'][-1]['ready'])
        self.assertFalse(after_invoice[1]['public_text']['stale'])

        queries = ('SELECT entity,entity_id,action,data,at FROM history ORDER BY id',
                   'SELECT id,message_id,company_id,name,sha256,status FROM documents ORDER BY id',
                   'SELECT document_id,classification,invoice_id FROM document_classification ORDER BY document_id')
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            expected = [db.execute(query).fetchall() for query in queries]
        async with self.engine.connect() as conn:
            actual = [[tuple(row) for row in (await conn.execute(text(query))).all()] for query in queries]
        self.assertEqual(actual, expected)

    async def test_cabinet_document_upload_rolls_back_files_and_retains_uncertain_commit(self):
        from sqlalchemy.ext.asyncio import AsyncSession

        day, browser, _ = await self._configure_card_edit()
        path = '/api/terms/1/documents'
        pg_root = self.root.parent / 'pg-card-edit'
        initial = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
        self.assertEqual(initial[0], 200)
        payload = {'date': day, 'version': initial[1]['results'][0]['version'], 'files': [
            {'name': 'first.pdf', 'data': 'Zmlyc3Q='}, {'name': 'second.pdf', 'data': 'c2Vjb25k'},
        ]}
        unrelated = pg_root / 'preexisting.txt'
        unrelated.write_text('Preexisting file', encoding='utf-8')

        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE documents ADD CHECK (name <> 'second.pdf')"))
        reply = await self.asgi(path, payload, browser)
        self.assertEqual(reply, (500, {'error': 'Внутренняя ошибка API'}))
        self.assertEqual({file.name for file in pg_root.rglob('*') if file.is_file()}, {'source.txt', 'preexisting.txt'})
        self.assertEqual(await self.asgi('/api/search?date=' + day, {}, browser, method='GET'), initial)
        async with self.engine.begin() as conn:
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM documents')), 0)
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM document_classification')), 0)
            self.assertEqual(await conn.scalar(text("SELECT count(*) FROM history WHERE entity='document'")), 0)
            await conn.execute(text('ALTER TABLE documents DROP CONSTRAINT documents_name_check'))

        original_commit = AsyncSession.commit

        async def commit_then_disconnect(session):
            await original_commit(session)
            raise ConnectionError('simulated response loss after database commit')

        with patch.object(AsyncSession, 'commit', commit_then_disconnect):
            self.assertEqual(await self.asgi(path, payload, browser), (500, {'error': 'Внутренняя ошибка API'}))
        stale = await self.asgi(path, payload, browser)
        self.assertEqual(stale[0], 409, stale[1])
        status, result = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
        self.assertEqual(status, 200)
        self.assertEqual([doc['name'] for doc in result['results'][0]['documents']], ['first.pdf', 'second.pdf'])
        self.assertTrue(all(doc['intact'] for doc in result['results'][0]['documents']))
        self.assertEqual(unrelated.read_text(), 'Preexisting file')
        self.assertEqual(len(list(pg_root.rglob('*.pdf'))), 2)

    async def test_cabinet_document_upload_cancel_waits_for_file_tracker_before_rollback(self):
        from sqlalchemy.ext.asyncio import AsyncSession

        day, browser, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        status, current = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
        self.assertEqual(status, 200)
        payload = {'date': day, 'version': current['results'][0]['version'],
                   'files': [{'name': 'cancelled.pdf', 'data': 'dGVzdA=='}]}
        started = threading.Event()
        release = threading.Event()
        file_published = threading.Event()
        rollback_checks = []
        original_save = trading.save_file
        original_rollback = AsyncSession.rollback

        def held_file_save(*args):
            started.set()
            if not release.wait(5):
                raise AssertionError('test did not release the upload writer')
            try:
                return original_save(*args)
            finally:
                file_published.set()

        async def observed_rollback(session):
            rollback_checks.append(file_published.is_set())
            return await original_rollback(session)

        with patch('trading.save_file', side_effect=held_file_save), \
                patch.object(AsyncSession, 'rollback', observed_rollback):
            task = asyncio.create_task(self.asgi('/api/terms/1/documents', payload, browser))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 5))
                for _ in range(2):
                    task.cancel()
                    await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 5)

        self.assertEqual(rollback_checks, [True])
        self.assertEqual(await self.asgi('/api/search?date=' + day, {}, browser, method='GET'), (200, current))
        self.assertFalse(list(pg_root.rglob('*.pdf')))
        async with self.engine.connect() as conn:
            self.assertEqual(await conn.scalar(text('SELECT count(*) FROM documents')), 0)

    async def test_pg_risk_decisions_match_sqlite_context_and_expire(self):
        import platform_pg_risk_decisions as decisions

        day = '2026-11-19'
        setup = (
            "INSERT INTO chats(name) VALUES ('Decision recipient')",
            "INSERT INTO companies(name,inn_status) VALUES ('Decision company','missing')",
            "INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at) "
            "VALUES (1,'2026-11-19',1,'a','a.txt','hash','2026-11-19')",
            "INSERT INTO offers(company_id,message_id) VALUES (1,1)",
            "INSERT INTO terms(offer_id,data) VALUES (1,'{}')",
        )
        risks = {1: ['identity_review', 'past_source_review', 'multiple_sources_review']}
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            for statement in setup:
                db.execute(statement)
            expected = trading.context_hash(db)
        async with self.engine.begin() as conn:
            for statement in setup:
                await conn.execute(text(statement))
            self.assertEqual(await decisions.context_hash(conn), expected)
            self.assertEqual(await decisions.apply_decisions(conn, 1, day, risks), risks)
            await conn.execute(text("""
                INSERT INTO risk_decisions(chat_id,date,term_id,risk,state_hash,reason,at)
                VALUES (1,:day,1,'past_source_review',:hash,'Approved',:day),
                       (1,:day,1,'identity_review',:hash,'Ignored',:day),
                       (1,:day,1,'multiple_sources_review','expired','Expired',:day)
            """), {'day': day, 'hash': expected})
            self.assertEqual(await decisions.apply_decisions(conn, 1, day, risks),
                             {1: ['identity_review', 'multiple_sources_review']})
            await conn.execute(text("UPDATE terms SET data='{\"rate\":\"1\"}'"))
            self.assertEqual(await decisions.apply_decisions(conn, 1, day, risks), risks)

    async def test_queue_task_sync(self):
        from sqlalchemy import text
        import asyncio
        from sqlalchemy.exc import SQLAlchemyError
        from platform_pg_queue import sync_tasks

        day = '2026-11-20'
        inserts = (
            "INSERT INTO chats(id,name,recipient) VALUES (1,'Source',0),(2,'Receiver',1)",
            "INSERT INTO companies(id,name,inn_status) VALUES (1,'Company','missing')",
            """INSERT INTO messages(id,chat_id,date,version,text,path,sha256,registered_at)
               VALUES (1,1,'2026-11-20',1,'','one','x','now'),
                      (2,1,'2026-11-19',1,'','two','x','now')""",
            "INSERT INTO offers(id,company_id,message_id) VALUES (1,1,1),(2,1,2)",
            "INSERT INTO terms(id,offer_id,data,active) VALUES (1,1,'{}',1),(2,1,'{}',0),(3,2,'{}',1)",
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as legacy:
            legacy.row_factory = sqlite3.Row
            for statement in inserts:
                legacy.execute(statement)
            for chat in (1, 2, 2):
                web_core.sync_tasks(legacy, chat, day)
            expected_tasks = [tuple(row) for row in legacy.execute(
                'SELECT id,chat_id,term_id,date FROM tasks ORDER BY id')]
            expected_audit = [(row[0], json.loads(row[1])) for row in legacy.execute(
                "SELECT entity_id,data FROM history WHERE entity='task' ORDER BY id")]

        async with self.sessions.begin() as session:
            for statement in inserts:
                await session.execute(text(statement))
            await sync_tasks(session, 1, day)
            with self.assertRaises(ValueError):
                await sync_tasks(session, 2, 'invalid')
            with self.assertRaisesRegex(ValueError, 'chats 3 not found'):
                await sync_tasks(session, 3, day)
            await session.execute(text(
                "ALTER TABLE history ADD CONSTRAINT reject_task_audit CHECK (entity <> 'task')"))
        with self.assertRaises(SQLAlchemyError):
            async with self.sessions.begin() as session:
                await sync_tasks(session, 2, day)
        async with self.sessions.begin() as session:
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM tasks')), 0)
            await session.execute(text('ALTER TABLE history DROP CONSTRAINT reject_task_audit'))
            await session.execute(text('ALTER TABLE tasks ALTER COLUMN id RESTART WITH 1'))

        async def run():
            async with self.sessions.begin() as session:
                await sync_tasks(session, 2, day)

        await asyncio.gather(run(), run())
        await run()
        async with self.sessions.begin() as session:
            rows = await session.execute(text('SELECT id,chat_id,term_id,date FROM tasks ORDER BY id'))
            self.assertEqual([tuple(row) for row in rows], expected_tasks)
            rows = await session.execute(text("SELECT entity_id,data FROM history WHERE entity='task' ORDER BY id"))
            self.assertEqual([(row[0], json.loads(row[1])) for row in rows], expected_audit)

    async def test_pg_common_preview_matches_sqlite_and_checks_selected_links(self):
        from unittest.mock import patch

        day, browser, legacy = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        content = b'%PDF fixture'
        for root in (self.root, pg_root):
            (root / 'preview.pdf').write_bytes(content)
        await self._seed_offer_projection_rows((
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                VALUES (1,1,'Preview','preview.pdf',:sha,'unverified')""", {'sha': trading.sha(content)}),
        ))
        path = '/api/common-preview'
        share = '/api/terms/1/documents/1/share'

        def legacy_post(target, payload):
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('POST', target, json.dumps(payload), {'Content-Type': 'application/json', **legacy})
                reply = conn.getresponse()
                return reply.status, json.loads(reply.read())

        async def search_payload():
            status, result = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
            self.assertEqual(status, 200, result)
            item = result['results'][0]
            self.assertEqual(item['term_id'], 1)
            return {'date': day, 'term_ids': [1], 'versions': {'1': item['version']},
                    'revisions': {'1': item['public_text']['revision']},
                    'comment_revisions': {'1': item['client_comment']['revision']}}

        async def compare(payload, expected):
            result = await self.asgi(path, payload, browser)
            self.assertEqual(result, legacy_post(path, payload))
            self.assertEqual(result[0], expected, result)
            return result[1]

        checks = [('cookie', '', 401), ('x-csrf-token', '', 403), ('host', 'invalid.test', 403),
                  ('origin', 'https://invalid.test', 403)]
        for name, value, status in checks:
            self.assertEqual((await self.asgi(path, {}, {**browser, name: value}))[0], status)
        payload = await search_payload()
        await compare(payload, 200)
        await compare({**payload, 'term_ids': [1, 1]}, 409)
        await compare({**payload, 'versions': {'1': 'stale'}}, 409)
        await compare({**payload, 'revisions': {'1': 99}}, 409)
        await compare({**payload, 'comment_revisions': {'1': 99}}, 409)

        with patch.dict(os.environ, {'PUBLIC_BASE_URL': 'https://files.example'}):
            with patch('secrets.token_urlsafe', return_value='a' * 43):
                self.assertEqual((await self.asgi(share, {'selected': True}, browser)),
                                 legacy_post(share, {'selected': True}))
            payload = await search_payload()
            preview = await compare(payload, 200)
            self.assertIn('https://files.example/public/documents/', preview['text'])
            with patch.dict(os.environ, {'PUBLIC_BASE_URL': ''}):
                preview = await compare(payload, 200)
                self.assertIn({'term_id': 1, 'reason': web_core.SHARE_ADDRESS_WARNING}, preview['warnings'])
            for root in (self.root, pg_root):
                (root / 'preview.pdf').write_bytes(b'different bytes')
            await compare(await search_payload(), 409)
            for root in (self.root, pg_root):
                (root / 'preview.pdf').write_bytes(content)
            await self._seed_offer_projection_rows((
                ("""INSERT INTO history(entity,entity_id,action,data,at)
                    VALUES ('document',1,'classification','{}','2026-11-19')""", {}),
            ))
            payload = await search_payload()
            await compare(payload, 409)
            self.assertEqual(await self.asgi(share, {'selected': False}, browser),
                             legacy_post(share, {'selected': False}))
            preview = await compare(await search_payload(), 200)
            self.assertNotIn('/public/documents/', preview['text'])

        async with self.engine.connect() as conn:
            self.assertEqual(await conn.scalar(text('SELECT COUNT(*) FROM blocks')), 0)
            self.assertEqual(await conn.scalar(text('SELECT COUNT(*) FROM sends')), 0)

    async def test_pg_queue_browser_projection_matches_sqlite(self):
        import platform_pg_card_search
        import platform_pg_queue

        day, browser, legacy = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        content = b'%PDF queue fixture'
        for root in (self.root, pg_root):
            (root / 'queue.pdf').write_bytes(content)

        def legacy_get(path):
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('GET', path, headers=legacy)
                reply = conn.getresponse()
                return reply.status, json.loads(reply.read())

        async def compare(path, expected=200):
            result = await self.asgi(path, {}, browser, method='GET')
            self.assertEqual(result, legacy_get(path))
            self.assertEqual(result[0], expected, result)
            return result[1]

        await self._seed_offer_projection_rows((
            ("UPDATE chats SET recipient=1 WHERE id=1", {}),
            ("INSERT INTO chats(id,name,recipient) VALUES (20,'Receiver',1),(21,'Dormant',0)", {}),
            ("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('term',1,'classification','{}','2026-11-19')""", {}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                VALUES (1,1,'Queue','queue.pdf',:sha,'unverified')""", {'sha': trading.sha(content)}),
            ("INSERT INTO document_classification(document_id,classification) VALUES (1,'company')", {}),
        ))
        async with self.sessions() as db:
            data = json.loads(await db.scalar(text('SELECT data FROM terms WHERE id=1')))
        data['field_provenance'] = {'category': {'message_id': 1, 'quote': 'строительные материалы'}}
        await self._seed_offer_projection_rows((
            ('UPDATE terms SET data=:data WHERE id=1', {'data': json.dumps(data)}),
        ))
        path = '/api/tasks?date='+day+'&chat_id=20'
        for key, value, status in (('cookie', '', 401), ('host', 'invalid.test', 403)):
            self.assertEqual((await self.asgi(path, {}, {**browser, key: value}, method='GET'))[0], status)
        await compare('/api/chats?date=invalid', 409)
        await compare('/api/tasks?date='+day+'&chat_id=100', 409)
        self.assertEqual((await compare('/api/tasks?date='+day+'&chat_id=21'))['tasks'], [])
        with patch.object(platform_pg_card_search, 'search', wraps=platform_pg_card_search.search) as search:
            catalog = await compare('/api/chats?date='+day)
        search.assert_awaited_once()
        self.assertEqual(catalog['past_dates'], [])
        with patch.object(platform_pg_queue, 'sync_tasks', wraps=platform_pg_queue.sync_tasks) as sync:
            self.assertEqual(await compare('/api/chats?date='+day), catalog)
        sync.assert_not_awaited()
        tasks = (await compare(path))['tasks']
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]['status'], 'review')
        self.assertEqual(tasks[0]['field_provenance']['category']['source_chat_id'], 1)
        self.assertFalse(tasks[0]['documents'][0]['share_selected'])
        with patch.dict(os.environ, {'PUBLIC_BASE_URL': 'https://files.example'}):
            with patch('secrets.token_urlsafe', return_value='q' * 43):
                share_path = '/api/terms/1/documents/1/share'
                pg_result = await self.asgi(share_path, {'selected': True}, browser)
                with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                    conn.request('POST', share_path, '{"selected":true}', {'Content-Type': 'application/json', **legacy})
                    reply = conn.getresponse()
                    self.assertEqual(pg_result, (reply.status, json.loads(reply.read())))
                self.assertEqual(pg_result[0], 200)
            selected = (await compare(path))['tasks'][0]
            self.assertTrue(selected['documents'][0]['share_selected'])
            self.assertEqual(selected['documents'][0]['share_url'], pg_result[1]['url'])
            self.assertEqual(selected['version'], tasks[0]['version'])
        self.assertEqual((await compare('/api/tasks?date='+day+'&chat_id=1'))['tasks'][0]['status'], 'excluded')
        await compare(path)
        tomorrow = '2026-11-20'
        with patch.object(platform_pg_card_search, 'search', wraps=platform_pg_card_search.search) as search:
            self.assertEqual((await compare('/api/chats?date='+tomorrow))['past_dates'], [{'date': day, 'count': 1}])
        search.assert_awaited_once()
        await self._seed_offer_projection_rows((
            ("""INSERT INTO blocks(id,chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,20,:day,'[]','[]','[]','plan','Text',:day)""", {'day': day}),
            ("""INSERT INTO sends(id,block_id,term_id,recorded_at)
                VALUES (1,1,1,:day)""", {'day': day}),
        ))
        self.assertEqual((await compare(path))['tasks'][0]['status'], 'sent')
        self.assertEqual((await compare('/api/chats?date='+tomorrow))['past_dates'], [])
        await self._seed_offer_projection_rows((
            ("""INSERT INTO corrections(send_id,reason,cancels,recorded_at)
                VALUES (1,'Wrong mark',1,:day)""", {'day': day}),
        ))
        self.assertEqual((await compare(path))['tasks'][0]['status'], 'review')
        await self._seed_offer_projection_rows((
            ("UPDATE terms SET active=0 WHERE id=1", {}),
            ("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('term',1,'withdraw','{"reason":"Removed"}','2026-11-19')""", {}),
        ))
        removed = (await compare(path))['tasks'][0]
        self.assertEqual(removed['status'], 'withdrawn')
        self.assertEqual(removed['withdrawal']['reason'], 'Removed')
        self.assertEqual((await compare('/api/chats?date='+tomorrow))['past_dates'], [])

    async def test_pg_queue_retries_serialization_and_rolls_back_failed_projection(self):
        import platform_pg_queue

        day, browser, _ = await self._configure_card_edit()
        await self._seed_offer_projection_rows((
            ("INSERT INTO chats(id,name,recipient) VALUES (20,'Queue receiver',1)", {}),
        ))
        path = '/api/tasks?date='+day+'&chat_id=20'
        with patch.object(platform_pg_queue, '_project_task', side_effect=ValueError('projection failed')):
            self.assertEqual(await self.asgi(path, {}, browser, method='GET'), (409, {'error': 'projection failed'}))
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM tasks')), 0)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM history WHERE entity='task'")), 0)

        original_sync = platform_pg_queue.sync_tasks
        first_inserted, second_snapshot = asyncio.Event(), asyncio.Event()
        attempts = []

        async def synchronized(session, chat, date):
            attempts.append(chat)
            if len(attempts) == 1:
                await original_sync(session, chat, date)
                first_inserted.set()
                await asyncio.wait_for(second_snapshot.wait(), 5)
            else:
                second_snapshot.set()
                await original_sync(session, chat, date)

        with patch.object(platform_pg_queue, 'sync_tasks', synchronized):
            first = asyncio.create_task(self.asgi(path, {}, browser, method='GET'))
            await asyncio.wait_for(first_inserted.wait(), 5)
            second = asyncio.create_task(self.asgi(path, {}, browser, method='GET'))
            results = await asyncio.wait_for(asyncio.gather(first, second), 5)
        self.assertEqual(attempts, [20, 20, 20])
        self.assertEqual([status for status, _ in results], [200, 200], results)
        self.assertEqual(results[0], results[1])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM tasks')), 1)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM history WHERE entity='task'")), 1)

        started, changed = asyncio.Event(), asyncio.Event()
        original_project = platform_pg_queue._project_task

        async def delayed_projection(*args):
            started.set()
            await asyncio.wait_for(changed.wait(), 5)
            return await original_project(*args)

        with patch.object(platform_pg_queue, '_project_task', delayed_projection):
            reading = asyncio.create_task(self.asgi(path, {}, browser, method='GET'))
            await asyncio.wait_for(started.wait(), 5)
            async with self.sessions.begin() as db:
                await db.execute(text("""
                    UPDATE terms SET data=jsonb_set(CAST(data AS jsonb),'{rate}','"9.00"')::text WHERE id=1
                """))
            changed.set()
            snapshot = await asyncio.wait_for(reading, 5)
        self.assertEqual(snapshot, results[0])
        fresh = await self.asgi(path, {}, browser, method='GET')
        self.assertEqual(fresh[1]['tasks'][0]['terms']['rate'], '9.00')
        self.assertNotEqual(fresh[1]['tasks'][0]['version'], snapshot[1]['tasks'][0]['version'])

    async def test_pg_queue_serializes_under_wa_write_gateway(self):
        # With the WA schema the gateway serializes the queue instead of the
        # repeatable-read retry above (platform_pg_write_gateway).
        import platform_pg_write_gateway
        wa_on = patch.object(platform_pg_write_gateway, 'wa_schema', AsyncMock(return_value=True))
        wa_on.start()
        self.addCleanup(wa_on.stop)
        import platform_pg_queue

        day, browser, _ = await self._configure_card_edit()
        await self._seed_offer_projection_rows((
            ("INSERT INTO chats(id,name,recipient) VALUES (20,'Queue receiver',1)", {}),
        ))
        path = '/api/tasks?date='+day+'&chat_id=20'
        with patch.object(platform_pg_queue, '_project_task', side_effect=ValueError('projection failed')):
            self.assertEqual(await self.asgi(path, {}, browser, method='GET'), (409, {'error': 'projection failed'}))
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM tasks')), 0)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM history WHERE entity='task'")), 0)

        original_sync = platform_pg_queue.sync_tasks
        first_inserted, release_first, second_entered = asyncio.Event(), asyncio.Event(), asyncio.Event()
        attempts = []

        async def synchronized(session, chat, date):
            attempts.append(chat)
            if len(attempts) == 1:
                await original_sync(session, chat, date)
                first_inserted.set()
                await asyncio.wait_for(release_first.wait(), 5)
            else:
                second_entered.set()
                await original_sync(session, chat, date)

        with patch.object(platform_pg_queue, 'sync_tasks', synchronized):
            first = asyncio.create_task(self.asgi(path, {}, browser, method='GET'))
            await asyncio.wait_for(first_inserted.wait(), 5)
            second = asyncio.create_task(self.asgi(path, {}, browser, method='GET'))
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(second_entered.wait(), 0.2)
            release_first.set()
            results = await asyncio.wait_for(asyncio.gather(first, second), 5)
        self.assertEqual(attempts, [20, 20])
        self.assertEqual([status for status, _ in results], [200, 200], results)
        self.assertEqual(results[0], results[1])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM tasks')), 1)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM history WHERE entity='task'")), 1)

        # The actual card endpoint waits until the queue projection commits.
        _, search = await self.asgi('/api/search?date='+day, {}, browser, method='GET')
        card = search['results'][0]
        payload = self._card_write_payload(card, {'client_fields': {'final_rate': '9,00'}})
        started, release_projection = asyncio.Event(), asyncio.Event()
        original_project = platform_pg_queue._project_task

        async def delayed_projection(*args):
            started.set()
            await asyncio.wait_for(release_projection.wait(), 5)
            return await original_project(*args)

        with patch.object(platform_pg_queue, '_project_task', delayed_projection):
            reading = asyncio.create_task(self.asgi(path, {}, browser, method='GET'))
            await asyncio.wait_for(started.wait(), 5)
            writer = asyncio.create_task(self.asgi('/api/terms/1/card', payload, browser))
            await asyncio.sleep(0.2)
            self.assertFalse(writer.done())
            release_projection.set()
            snapshot, changed = await asyncio.wait_for(asyncio.gather(reading, writer), 5)
        self.assertEqual(snapshot, results[0])
        self.assertEqual(changed[0], 200, changed)
        _, fresh = await self.asgi('/api/search?date='+day, {}, browser, method='GET')
        self.assertEqual(fresh['results'][0]['final_rate'], '9.00')
        self.assertNotEqual(fresh['results'][0]['version'], card['version'])

    async def test_pg_gateway_does_not_protect_against_direct_sql_bypass(self):
        import platform_pg_write_gateway

        await self._configure_card_edit()
        async with self.sessions() as reader:
            await platform_pg_write_gateway.acquire(reader)
            before = await reader.scalar(text('SELECT data FROM terms WHERE id=1'))
            async with self.sessions.begin() as bypass:
                await bypass.execute(text("""
                    UPDATE terms SET data=jsonb_set(CAST(data AS jsonb),'{rate}','"9.00"')::text WHERE id=1
                """))
            self.assertNotEqual(before, await reader.scalar(text('SELECT data FROM terms WHERE id=1')))

    async def test_pg_browser_block_prepare_read_and_staleness_match_sqlite(self):
        day, browser, legacy = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        body = b'%PDF block fixture'
        for root in (self.root, pg_root):
            (root / 'block.pdf').write_bytes(body)
        await self._seed_offer_projection_rows((
            ("INSERT INTO chats(id,name,recipient) VALUES (20,'Block receiver',1)", {}),
            ("UPDATE companies SET inn='7707083893',inn_status='unverified' WHERE id=1", {}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                VALUES (1,1,'Block file','block.pdf',:sha,'unverified')""", {'sha': trading.sha(body)}),
            ("INSERT INTO document_classification(document_id,classification) VALUES (1,'company')", {}),
        ))

        async def compare(path, payload=None, expected=200):
            method = 'GET' if payload is None else 'POST'
            result = await self.asgi(path, payload or {}, browser, method=method)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request(method, path, None if payload is None else json.dumps(payload),
                             {'Content-Type': 'application/json', **legacy})
                reply = conn.getresponse()
                self.assertEqual(result, (reply.status, json.loads(reply.read())))
            self.assertEqual(result[0], expected, result)
            return result[1]

        task = (await compare('/api/tasks?date='+day+'&chat_id=20'))['tasks'][0]
        self.assertEqual(task['status'], 'pending', task['reasons'])
        payload = {'chat_id': 20, 'date': day, 'task_ids': [task['id']],
                   'versions': {str(task['id']): task['version']}}
        for name, value, status in (('cookie', '', 401), ('origin', 'https://invalid.test', 403),
                                    ('x-csrf-token', '', 403)):
            self.assertEqual((await self.asgi('/api/blocks', payload, {**browser, name: value}))[0], status)
        await compare('/api/blocks/99', expected=409)
        await compare('/api/blocks', {**payload, 'versions': {}}, 409)
        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE web_blocks ADD CONSTRAINT test_draft_rejected CHECK (version='never')"))
        self.assertEqual((await self.asgi('/api/blocks', payload, browser))[0], 500)
        async with self.engine.begin() as conn:
            self.assertEqual(await conn.scalar(text('SELECT COUNT(*) FROM blocks')), 0)
            self.assertEqual(await conn.scalar(text('SELECT COUNT(*) FROM web_blocks')), 0)
            await conn.execute(text('ALTER TABLE web_blocks DROP CONSTRAINT test_draft_rejected'))
            await conn.execute(text('ALTER TABLE blocks ALTER COLUMN id RESTART WITH 1'))
        share = '/api/terms/1/documents/1/share'
        with patch.dict(os.environ, {'PUBLIC_BASE_URL': 'https://files.example'}):
            with patch('secrets.token_urlsafe', return_value='b' * 43):
                await compare(share, {'selected': True})
            prepared = await compare('/api/blocks', payload)
            self.assertIn('https://files.example/public/documents/', prepared['text'])
            path = '/api/blocks/'+str(prepared['id'])
            self.assertFalse((await compare(path))['stale'])
            with patch.dict(os.environ, {'PUBLIC_BASE_URL': ''}):
                self.assertTrue((await compare(path))['stale'])
            await compare(share, {'selected': False})
            self.assertTrue((await compare(path))['stale'])
        second = await compare('/api/blocks', payload)
        path = '/api/blocks/'+str(second['id'])
        self.assertFalse((await compare(path))['stale'])
        card = (await compare('/api/search?date='+day))['results'][0]
        await compare('/api/terms/1/public-text', {'date': day, 'version': card['version'],
                      'revision': card['public_text']['revision'], 'text': 'Updated after prepare'})
        self.assertTrue((await compare(path))['stale'])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT COUNT(*) FROM web_blocks')), 2)
            self.assertEqual(await db.scalar(text('SELECT COUNT(*) FROM sends')), 0)

    async def test_pg_web_block_migration_preserves_cli_block_and_rolls_back(self):
        version = self.migration.VERSION
        async with self.engine.begin() as conn:
            # Downgrade the fixture only to replay the migration across an existing block.
            await conn.execute(text('DROP TABLE web_blocks'))
            await conn.execute(text('UPDATE platform_schema_version SET version=11'))
            await conn.execute(text("INSERT INTO chats(name) VALUES ('Legacy block source')"))
            await conn.execute(text("""
                INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,'2026-11-19','[]','[]','[]','cli-hash','CLI draft','2026-11-19')
            """))
        migrations = self.migration.MIGRATIONS

        async def fail(connection):
            await migrations[11](connection)
            raise RuntimeError('injected migration failure')

        with patch.object(self.migration, 'MIGRATIONS', (*migrations[:11], fail, *migrations[12:])):
            with self.assertRaisesRegex(RuntimeError, 'injected migration failure'):
                await self.migration.migrate(self.engine)
        async with self.engine.connect() as conn:
            self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 11)
            self.assertIsNone(await conn.scalar(text("SELECT to_regclass('web_blocks')")))
            self.assertEqual(await conn.scalar(text('SELECT text FROM blocks WHERE id=1')), 'CLI draft')

        # Limit replay to v12 to keep this fixture independent from later migrations.
        with patch.object(self.migration, 'MIGRATIONS', migrations[:12]), patch.object(self.migration, 'VERSION', 12):
            await self.migration.migrate(self.engine)
            await self.migration.migrate(self.engine)
        async with self.engine.connect() as conn:
            self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 12)
            self.assertEqual(await conn.scalar(text('SELECT COUNT(*) FROM web_blocks')), 0)
            self.assertEqual(await conn.scalar(text('SELECT text FROM blocks WHERE id=1')), 'CLI draft')
        self.assertGreaterEqual(version, 12)

    async def test_pg_confirm_matches_sqlite_for_partial_replay_and_explicit_repeat(self):
        day, browser, legacy = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        document = b'synthetic transmission attachment'
        for root in (self.root, pg_root):
            (root / 'send.pdf').write_bytes(document)
        await self._seed_offer_projection_rows((
            ("INSERT INTO chats(id,name,recipient) VALUES (20,'Transmission recipient',1)", {}),
            ("UPDATE companies SET inn='7707083893',inn_status='unverified' WHERE id=1", {}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                VALUES (1,1,'Send fixture','send.pdf',:sha,'unverified')""", {'sha': trading.sha(document)}),
            ("INSERT INTO document_classification(document_id,classification) VALUES (1,'company')", {}),
        ))

        async def compare(path, payload=None, expected=200):
            method = 'GET' if payload is None else 'POST'
            result = await self.asgi(path, payload or {}, browser, method=method)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request(method, path, None if payload is None else json.dumps(payload),
                             {'Content-Type': 'application/json', **legacy})
                reply = conn.getresponse()
                self.assertEqual(result, (reply.status, json.loads(reply.read())))
            self.assertEqual(result[0], expected, result)
            return result[1]

        task = (await compare('/api/tasks?date='+day+'&chat_id=20'))['tasks'][0]
        block = await compare('/api/blocks', {'chat_id': 20, 'date': day, 'task_ids': [task['id']],
                              'versions': {str(task['id']): task['version']}})
        path = f"/api/blocks/{block['id']}/send"
        payload = {'operation_id': 'fact-preview-term', 'version': block['version'],
                   'task_ids': [task['id']], 'actual_text': 'Synthetic actual text', 'actual_time': '12:34'}
        for key, value, status in (('cookie', '', 401), ('origin', 'https://wrong.test', 403),
                                   ('x-csrf-token', '', 403)):
            self.assertEqual((await self.asgi(path, payload, {**browser, key: value}))[0], status)
        with self.assertRaisesRegex(ConnectionError, 'response lost'):
            await self.asgi(path, payload, browser, lose_response=True)
        sent = await compare(path, payload)
        self.assertEqual(await compare(path, payload), sent)
        await compare(path, {**payload, 'actual_text': 'changed key data'}, 409)
        duplicate = await compare(path, {**payload, 'operation_id': 'fact-preview-copy'}, 409)
        self.assertTrue(duplicate['current']['block']['stale'])
        self.assertEqual(duplicate['current']['tasks'][0]['status'], 'sent')
        document_only = {**payload, 'operation_id': 'fact-document-only', 'task_ids': [], 'document_ids': [1],
                         'stale_send_confirmed': True}
        await compare(path, document_only, 409)
        explicit_document = {**document_only, 'actual_document_confirmed': True,
                             'actual_document_reason': 'Test observed'}
        attachment = await compare(path, explicit_document)
        self.assertIn('непроверенный документ', attachment['warning'])
        repeat = await compare(path, {**payload, 'operation_id': 'fact-repeat-explicit', 'repeat': True})
        self.assertIn('Повторная фактическая отправка', repeat['warning'])
        correction_path = '/api/correction'
        annotation = {'send_id': sent['id'], 'reason': 'Test annotation', 'cancels': False}
        await compare(correction_path, {**annotation, 'send_id': True}, 409)
        await compare(correction_path, {**annotation, 'send_id': 999}, 409)
        await compare(correction_path, {**annotation, 'reason': ''}, 409)
        counter = await compare(correction_path, annotation)
        self.assertEqual(counter['correction_id'], 1)
        for entry in (sent, repeat):
            await compare(correction_path, {'send_id': entry['id'], 'reason': 'Test correction', 'cancels': True})
        tasks = (await compare('/api/tasks?date='+day+'&chat_id=20'))['tasks']
        self.assertEqual(tasks[0]['status'], 'pending')
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM history WHERE entity='send' AND action='correction'")), 3)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM corrections')), 3)
        sql = "SELECT id,block_id,term_id,document_id,actual_text,actual_hash,actual_time FROM sends ORDER BY id"
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            baseline = db.execute(sql).fetchall()
        async with self.sessions() as db:
            result = await db.execute(text(sql))
            self.assertEqual([tuple(row) for row in result], baseline)

    async def test_pg_confirm_serializes_different_keys_and_rolls_back_late_failure(self):
        day, browser, _ = await self._configure_card_edit()
        await self._seed_offer_projection_rows((
            ("INSERT INTO chats(id,name,recipient) VALUES (20,'Concurrent receipt',1)", {}),
            ("UPDATE companies SET inn='7707083893',inn_status='unverified' WHERE id=1", {}),
        ))
        status, queue = await self.asgi('/api/tasks?date='+day+'&chat_id=20', {}, browser, method='GET')
        self.assertEqual(status, 200, queue)
        task = queue['tasks'][0]
        status, block = await self.asgi('/api/blocks', {'chat_id': 20, 'date': day, 'task_ids': [task['id']],
                                        'versions': {str(task['id']): task['version']}}, browser)
        self.assertEqual(status, 200, block)
        path = f"/api/blocks/{block['id']}/send"
        status, second = await self.asgi('/api/blocks', {'chat_id': 20, 'date': day, 'task_ids': [task['id']],
                                         'versions': {str(task['id']): task['version']}}, browser)
        self.assertEqual(status, 200, second)
        self.assertNotEqual(second['id'], block['id'])

        def payload(key):
            return {'operation_id': key, 'version': block['version'], 'task_ids': [task['id']]}

        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE operations ADD CHECK (key!='fail-at-last-operation')"))
        self.assertEqual((await self.asgi(path, payload('fail-at-last-operation'), browser))[0], 500)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM sends')), 0)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM history WHERE action='actual_send'")), 0)

        results = await asyncio.gather(self.asgi(path, payload('concurrent-send-a'), browser),
                                       self.asgi(f"/api/blocks/{second['id']}/send", payload('concurrent-send-b'), browser))
        self.assertEqual(sorted(status for status, _ in results), [200, 409], results)
        self.assertIn('Уже отправлено', next(value['error'] for status, value in results if status == 409))
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM sends')), 1)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM history WHERE action='actual_send'")), 1)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM operations')), 1)

    async def test_pg_history_matches_sqlite_transmission_and_correction_order(self):
        day, browser, legacy = await self._configure_card_edit()
        path = '/api/history'

        def legacy_get():
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('GET', path, headers=legacy)
                reply = conn.getresponse()
                return reply.status, json.loads(reply.read())

        self.assertEqual(await self.asgi(path, {}, {**browser, 'cookie': ''}, method='GET'),
                         (401, {'error': 'Требуется вход'}))
        self.assertEqual(await self.asgi(path, {}, {**browser, 'host': 'invalid.test'}, method='GET'),
                         (403, {'error': 'Недопустимый адрес'}))
        self.assertEqual(await self.asgi(path, {}, browser, method='GET'), legacy_get())
        await self._seed_offer_projection_rows((
            ("""INSERT INTO blocks(id,chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,1,:day,'[]','[]','[]','plan','Text',:day)""", {'day': day}),
            ("""INSERT INTO sends(id,block_id,term_id,actual_text,actual_hash,recorded_at,actual_time)
                VALUES (1,1,1,'Original text','hash',:day,'09:30'),(2,1,1,NULL,NULL,:day,NULL)""", {'day': day}),
            ("""INSERT INTO corrections(send_id,reason,cancels,recorded_at)
                VALUES (1,'Corrected time',0,:day),(1,'Wrong mark',1,:day),(2,'Still sent',0,:day)""", {'day': day}),
            ("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('block',1,'actual_send','{}',:day)""", {'day': day}),
        ))
        status, result = await self.asgi(path, {}, browser, method='GET')
        self.assertEqual((status, result), legacy_get())
        self.assertEqual([send['id'] for send in result['sends']], [2, 1])
        self.assertEqual([c['cancels'] for c in result['sends'][1]['corrections']], [0, 1])
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE platform_schema_version SET version=999'))
        self.assertEqual((await self.asgi(path, {}, browser, method='GET'))[0], 503)

    async def test_pg_agent_browser_read_projections_match_sqlite(self):
        day, browser, legacy = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        content = b'%PDF agent parity fixture'
        path = '/agent/v1/query'
        auth = {'Authorization': 'Bearer ' + KEY}
        for root in (self.root, pg_root):
            (root / 'agent-document.pdf').write_bytes(content)
        await self._seed_offer_projection_rows((
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256)
                VALUES (1,1,'Agent fixture','agent-document.pdf',:sha)""", {'sha': trading.sha(content)}),
            ("INSERT INTO document_classification(document_id,classification) VALUES (1,'company')", {}),
        ))

        async def compare(command, payload, status=200):
            return await self.compare(path, {'command': command, 'payload': payload}, auth, status)

        matching = await compare('search', {'date': day})
        self.assertEqual(matching, await compare('card-search', {'date': day}))
        await compare('search', {'date': 'invalid'}, 422)
        document = await compare('document-read', {'document_id': 1})
        self.assertEqual(base64.b64decode(document['data']), content)
        for args in ({'document_id': True}, {'document_id': 2}, {'document_id': 1, 'extra': True}):
            await compare('document-read', args, 422)

        token = 'h' * 43
        with patch.dict(os.environ, {'PUBLIC_BASE_URL': 'https://files.example'}):
            share = '/api/terms/1/documents/1/share'
            with patch('secrets.token_urlsafe', return_value=token):
                self.assertEqual((await self.asgi(share, {'selected': True}, browser))[0], 200)
                with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                    conn.request('POST', share, '{"selected":true}', {'Content-Type': 'application/json', **legacy})
                    self.assertEqual(conn.getresponse().status, 200)

            history = await compare('history', {})
            self.assertEqual(set(history), {'history', 'requests', 'blocks', 'sends'})
            self.assertIn('[скрыто]', json.dumps(history, ensure_ascii=False))
            self.assertNotIn(token, json.dumps(history, ensure_ascii=False))
            matching = await compare('search', {'date': day})
            self.assertNotIn(token, json.dumps(matching))
            item = matching['items'][0]
            payload = {
                'date': day, 'term_ids': [1], 'versions': {'1': item['version']},
                'revisions': {'1': item['public_text']['revision']},
                'comment_revisions': {'1': item['client_comment']['revision']},
            }
            preview = await compare('common-preview', payload)
            self.assertIn('https://files.example/public/documents/' + token, preview['text'])
            await compare('common-preview', {**payload, 'versions': {'1': 'stale'}}, 422)

        for root in (self.root, pg_root):
            (root / 'agent-document.pdf').write_bytes(b'tampered')
        await compare('document-read', {'document_id': 1}, 422)
        for root in (self.root, pg_root):
            with (root / 'agent-document.pdf').open('wb') as oversized:
                oversized.truncate(10 * 1024 * 1024 + 1)
        await compare('document-read', {'document_id': 1}, 422)

        await self._seed_offer_projection_rows((
            ("""INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (1,1,'{"number":"42"}',:day)""", {'day': day}),
            ("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,1,'Invoice evidence')", {}),
            ("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('invoice',1,'note','{}',:day)""", {'day': day}),
        ))
        invoice = await compare('invoice-show', {'invoice_id': 1})
        self.assertEqual(invoice['invoice']['number'], '42')
        self.assertEqual(invoice['offers'][0]['reason'], 'Invoice evidence')
        self.assertRegex(invoice['version'], r'^[0-9a-f]{64}$')
        await compare('invoice-show', {'invoice_id': 2}, 422)

        from platform_pg_api import create_app

        self.app = create_app(self.sessions)
        await compare('history', {})
        for command in ('search', 'common-preview', 'document-read', 'invoice-show'):
            self.assertEqual((await self.asgi(path, {'command': command, 'payload': {}}, auth))[0], 422)

    async def test_pg_export_matches_all_sqlite_markdown_reports(self):
        import platform_pg_export

        day, _, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        await self._seed_offer_projection_rows((
            ("INSERT INTO requests(message_id,data) VALUES (1,'{}')", {}),
            ("""INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,:day,'[]','[]',:plan,'hash','Тестовый план',:day)""",
             {'day': day, 'plan': trading.canonical([{'term_id': 1}])}),
            ("""INSERT INTO sends(block_id,term_id,actual_text,recorded_at)
                VALUES (1,1,'Тестовый факт',:day),(1,1,NULL,:day)""", {'day': day}),
        ))
        payload = {'date': day}
        with patch.object(trading, 'now', return_value='2026-11-20T00:00:00+01:00'):
            with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
                db.row_factory = sqlite3.Row
                expected = trading.execute(db, self.root, 'export', payload)
            async with self.sessions() as db:
                actual = await platform_pg_export.export(db, pg_root, payload)
                with self.assertRaisesRegex(ValueError, 'report already exists'):
                    await platform_pg_export.export(db, pg_root, payload)
        self.assertEqual(actual, expected)
        for field in ('path', 'index', 'requests', 'plans', 'sends'):
            self.assertEqual((pg_root / actual[field]).read_bytes(),
                             (self.root / expected[field]).read_bytes())

    async def test_pg_agent_pricing_and_company_vat_match_sqlite(self):
        day, _, _ = await self._configure_card_edit()
        auth = {'Authorization': 'Bearer ' + KEY}
        await self._seed_offer_projection_rows((
            ("INSERT INTO terms(offer_id,data) SELECT offer_id,data FROM terms WHERE id=1", {}),
            ("UPDATE terms SET data=:data", {'data': trading.canonical({'rate': '5'})}),
        ))

        async def execute(command, payload, key, status=200):
            return await self.compare('/agent/v1/execute', {'command': command, 'payload': payload},
                                      {**auth, 'Idempotency-Key': 'test-pricing-' + key}, status)

        async def version(identifier):
            data = {'entity': 'term', 'id': identifier}
            result = await self.compare('/agent/v1/query', {'command': 'entity-version', 'payload': data},
                                        auth, 200)
            return result['version']

        base = {'markup': '1.5', 'reason': 'Agreed', 'source': 'Operator'}
        single = {**base, 'term_id': 1, 'expected_versions': {'1': await version(1)}}
        saved = await execute('pricing', single, 'pricing-single')
        self.assertEqual(await execute('pricing', single, 'pricing-single'), saved)
        await execute('pricing', single, 'pricing-stale', 409)
        await execute('pricing', {**single, 'reason': ''}, 'pricing-stale-malformed', 409)
        batch = {**base, 'term_ids': [2, 1], 'expected_versions': {'1': await version(1), '2': await version(2)}}
        group = await execute('pricing', batch, 'pricing-group')
        self.assertEqual(len(group['pricing_ids']), 2)
        single['expected_versions'] = {'1': await version(1)}
        batch['expected_versions'] = {'1': await version(1), '2': await version(2)}
        for payload in ({**batch, 'term_id': 1}, {**batch, 'term_ids': [1, 1]},
                        {**single, 'expected_versions': {}}, {**single, 'reason': ''}, {**single, 'source': ''}):
            await execute('pricing', payload, 'pricing-invalid', 422)
        vat = {'company_id': 1, 'date': day, 'value': 'НДС 10%', 'source': 'Operator', 'status': 'user_confirmed'}
        await execute('company-vat', vat, 'vat-company')
        for invalid in ({**vat, 'company_id': True}, {**vat, 'company_id': 999},
                        {**vat, 'value': ''}, {**vat, 'status': 'unknown'}):
            await execute('company-vat', invalid, 'vat-invalid', 422)

    async def test_pg_agent_queue_and_prepare_match_sqlite_and_replay(self):
        day, browser, legacy = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        content = b'agent preparation fixture'
        for root in (self.root, pg_root):
            (root / 'agent-prepare.pdf').write_bytes(content)
        await self._seed_offer_projection_rows((
            ("INSERT INTO chats(id,name,recipient) VALUES (20,'Agent prepare recipient',1)", {}),
            ("UPDATE companies SET inn='7707083893',inn_status='unverified' WHERE id=1", {}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256)
                VALUES (1,1,'Agent prepare','agent-prepare.pdf',:sha)""", {'sha': trading.sha(content)}),
            ("INSERT INTO document_classification(document_id,classification) VALUES (1,'company')", {}),
        ))
        auth = {'Authorization': 'Bearer ' + KEY}

        async def execute(command, payload, key, status=200):
            return await self.compare('/agent/v1/execute', {'command': command, 'payload': payload},
                                      {**auth, 'Idempotency-Key': key}, status)

        with patch.dict(os.environ, {'PUBLIC_BASE_URL': 'https://files.example'}):
            share_path = '/api/terms/1/documents/1/share'
            with patch('secrets.token_urlsafe', return_value='f' * 43):
                self.assertEqual((await self.asgi(share_path, {'selected': True}, browser))[0], 200)
                with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                    conn.request('POST', share_path, '{"selected":true}', {'Content-Type': 'application/json', **legacy})
                    self.assertEqual(conn.getresponse().status, 200)
            query = {'chat_id': 20, 'date': day}
            tasks = await execute('queue', query, 'agent-read-queue')
            self.assertNotIn('f' * 43, json.dumps(tasks))
            self.assertEqual(await execute('queue', query, 'agent-read-queue'), tasks)
            for invalid in ({**query, 'extra': 1}, {**query, 'chat_id': 2**65}, {**query, 'date': 'invalid'}):
                await execute('queue', invalid, 'queue-error-case', 422)
            await execute('queue', {**query, 'date': '2026-11-20'}, 'agent-read-queue', 409)
            task = tasks['items'][0]
            payload = {**query, 'task_ids': [task['id']], 'versions': {str(task['id']): task['version']}}
            await execute('prepare', {**payload, 'versions': {}}, 'agent-stale-prepare', 422)
            prepared = await execute('prepare', payload, 'agent-prepare-block')
            self.assertIn('https://files.example/public/documents/' + 'f' * 43, prepared['text'])
            self.assertEqual(await execute('prepare', payload, 'agent-prepare-block'), prepared)
            await execute('prepare', {**payload, 'versions': {}}, 'agent-prepare-block', 409)
            operation = await self.compare('/agent/v1/query',
                {'command': 'operation-status', 'payload': {'idempotency_key': 'agent-prepare-block'}}, auth, 200)
            self.assertEqual(operation['result'], prepared)
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(text('SELECT COUNT(*) FROM blocks')), 1)
            self.assertEqual(await session.scalar(text('SELECT COUNT(*) FROM sends')), 0)

    async def test_pg_agent_card_save_and_document_upload_match_sqlite_with_replay(self):
        from uuid import UUID

        day, browser, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        auth = {'Authorization': 'Bearer ' + KEY}
        execute_path = '/agent/v1/execute'
        doc = b'd' * (800 * 1024)  # Base64 exceeds the normal request cap but fits the upload cap.

        async def card():
            status, body = await self.asgi('/api/search?date='+day, {}, browser, method='GET')
            self.assertEqual(status, 200, body)
            return body['results'][0]

        async def compare(command, payload, key, status=200):
            return await self.compare(execute_path, {'command': command, 'payload': payload},
                                      {**auth, 'Idempotency-Key': key}, status)

        item = await card()
        change = { 'term_id': 1, 'card': self._card_write_payload(item, {'client_fields': {'subject': 'Synthetic agent subject'}}) }
        saved = await compare('card-save', change, 'agent-card-save-test')
        self.assertEqual(await compare('card-save', change, 'agent-card-save-test'), saved)
        await compare('card-save', {**change, 'card': {**change['card'], 'version': 'stale'}}, 'agent-card-save-test', 409)
        await compare('card-save', change, 'agent-stale-card', 422)
        item = await card()
        self.assertEqual(item['client_fields']['subject'], 'Synthetic agent subject')
        await compare('card-save', {**change, 'card': {'oversize': 'x' * 1_000_000}}, 'agent-card-oversize', 422)
        upload = {'term_id': 1, 'date': day, 'version': item['version'],
                  'files': [{'name': 'Agent fixture.pdf', 'data': base64.b64encode(doc).decode()}]}
        with patch('trading.uuid.uuid4', return_value=UUID(int=1234)), \
             patch.object(trading, 'now', return_value=day + 'T12:00:00+01:00'):
            command = {'command': 'document-upload', 'payload': upload}
            headers = {**{key.lower(): value for key, value in auth.items()}, 'idempotency-key': 'agent-upload-test'}
            with self.assertRaisesRegex(ConnectionError, 'response lost'):
                await self.asgi(execute_path, command, headers, lose_response=True)
            uploaded = await compare('document-upload', upload, 'agent-upload-test')
            self.assertEqual(await compare('document-upload', upload, 'agent-upload-test'), uploaded)
            await compare('document-upload', upload, 'agent-stale-upload', 422)
        self.assertEqual(len(uploaded['documents']), 1)
        record = uploaded['documents'][0]
        for root in (self.root, pg_root):
            self.assertEqual((root / record['path']).read_bytes(), doc)
        operation = await self.compare('/agent/v1/query',
            {'command': 'operation-status', 'payload': {'idempotency_key': 'agent-upload-test'}}, auth, 200)
        self.assertEqual(operation['result'], uploaded)
        audit_sql = "SELECT data FROM history WHERE entity='document' AND action='upload'"
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT COUNT(*) FROM documents')), 1)
            self.assertEqual(json.loads(await db.scalar(text(audit_sql)))['source'], 'Загрузка через API агента')
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            self.assertEqual(json.loads(db.execute(audit_sql).fetchone()[0])['source'], 'Загрузка через API агента')

    async def test_pg_agent_document_upload_late_failure_rolls_back_file_and_operation(self):
        day, browser, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        auth = {'authorization': 'Bearer ' + KEY}
        _, body = await self.asgi('/api/search?date='+day, {}, browser, method='GET')
        payload = {'term_id': 1, 'date': day, 'version': body['results'][0]['version'],
                   'files': [{'name': 'Late failure.pdf', 'data': base64.b64encode(b'data').decode()}]}
        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE operations ADD CHECK (key!='agent:upload-late-failure')"))
        status, result = await self.asgi('/agent/v1/execute', {'command': 'document-upload', 'payload': payload},
                                         {**auth, 'idempotency-key': 'upload-late-failure'})
        self.assertEqual((status, result), (500, {'error': 'Внутренняя ошибка API'}))
        self.assertEqual(list(pg_root.rglob('*.pdf')), [])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM documents')), 0)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM history WHERE entity='document'")), 0)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM operations')), 0)

    async def test_pg_agent_invoice_update_matches_sqlite_for_partial_provenance_and_conflicts(self):
        day, _, _ = await self._configure_card_edit()
        auth = {'Authorization': 'Bearer ' + KEY}
        data = {'number': 'A-1', 'amount': '123.45', 'currency': 'RUB', 'subject': 'Original',
                'field_provenance': {'amount': {'document_id': 1, 'operator_text': 'printed amount'}}}
        await self._seed_offer_projection_rows((
            ("""INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (1,1,:data,:day)""", {'data': trading.canonical(data), 'day': day}),
            ("INSERT INTO documents(message_id,company_id,name,path,sha256) VALUES (1,1,'Source invoice','invoice.pdf','sha')", {}),
            ("INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (1,'invoice',1)", {}),
        ))

        async def query():
            return await self.compare('/agent/v1/query', {'command': 'invoice-show', 'payload': {'invoice_id': 1}}, auth, 200)

        async def execute(payload, key, status=200):
            return await self.compare('/agent/v1/execute', {'command': 'invoice-update', 'payload': payload},
                                      {**auth, 'Idempotency-Key': key}, status)

        with patch('trading.now', return_value='2026-11-19T12:00:00+01:00'):
            current = await query()
            payload = {'invoice_id': 1, 'expected_version': current['version'], 'reason': 'Synthetic correction',
                       'data': {'amount': '220.00'}}
            await execute(payload, 'invoice-evidence-missing', 422)
            patch_data = {**payload['data'], 'field_provenance': {'amount': None}}
            request = {**payload, 'data': patch_data}
            saved = await execute(request, 'invoice-evidence-cleared')
            self.assertEqual(saved, {'invoice_id': 1})
            self.assertEqual(await execute(request, 'invoice-evidence-cleared'), saved)
            await execute({**request, 'reason': 'different'}, 'invoice-evidence-cleared', 409)
            await execute(request, 'invoice-stale-version', 409)
            updated = await query()
            self.assertEqual(updated['invoice']['amount'], '220.00')
            self.assertEqual(updated['invoice']['subject'], 'Original')
            self.assertEqual(updated['invoice']['field_provenance'], {})
            self.assertNotEqual(updated['version'], current['version'])

    async def test_pg_agent_status_and_review_match_sqlite(self):
        day, browser, legacy = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        auth = {'Authorization': 'Bearer ' + KEY}

        async def compare(command):
            return await self.compare('/agent/v1/query', {'command': command, 'payload': {}}, auth, 200)

        for command in ('status', 'list', 'review'):
            await compare(command)

        good = b'Locally verified document'
        clean_text = 'Unrelated offer'
        for root in (self.root, pg_root):
            (root / 'good.bin').write_bytes(good)
            (root / 'clean.txt').write_text(clean_text, encoding='utf-8')
        terms = {
            'category': 'Any', 'rate': '5', 'rate_unit': '%', 'scope_confirmed': True,
            'field_provenance': {'category': {'message_id': 1, 'quote': 'строительные материалы'}},
        }
        clean_terms = {key: value for key, value in terms.items() if key != 'field_provenance'}
        await self._seed_offer_projection_rows((
            ("INSERT INTO chats(name) VALUES ('Earlier source')", {}),
            ("INSERT INTO companies(name,inn,inn_status) VALUES ('Clean','7707083893','verified')", {}),
            ("UPDATE messages SET source_id='original' WHERE id=1", {}),
            ("""INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (2,'2026-11-18',1,'Earlier','earlier.txt','x',:day),
                       (1,:day,1,:clean,'clean.txt',:digest,:day)""",
             {'day': day, 'clean': clean_text, 'digest': trading.sha(clean_text.encode())}),
            ("""INSERT INTO messages(chat_id,date,source_id,version,text,path,sha256,registered_at)
                VALUES (1,:day,'original',2,'Later version','later.txt','x',:day)""", {'day': day}),
            ("INSERT INTO offers(company_id,message_id) VALUES (1,2),(3,3)", {}),
            ("UPDATE terms SET data=:terms WHERE id=1", {'terms': json.dumps(terms)}),
            ("INSERT INTO terms(offer_id,data) VALUES (3,:terms)", {'terms': json.dumps(clean_terms)}),
            ("INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (2,'0.40','Clean',:day)", {'day': day}),
            ("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('pricing',2,'set','{"source":"User"}',:day),
                       ('chat',1,'platform','{"platform":"telegram"}',:day),
                       ('document_issue',NULL,'open',:issue,:day)""",
             {'day': day, 'issue': json.dumps({'invoice_id': 1, 'name': 'Missing invoice'})}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                VALUES (1,1,'Missing verified','lost.bin','old','verified'),
                       (1,1,'Pending','pending.bin','old','unverified'),
                       (1,1,'Good','good.bin',:digest,'verified')""", {'digest': trading.sha(good)}),
            ("""INSERT INTO requests(message_id,data)
                VALUES (1,'{"kind":"ambiguous","text":"Question"}'),(1,'{"kind":"request","text":"Request"}')""", {}),
            ("""INSERT INTO coverage(chat_id,data,recorded_at)
                VALUES (1,:coverage,:day)""", {'day': day, 'coverage': '{"complete":false}'}),
            ("""INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (1,1,'{"number":"42"}',:day)""", {'day': day}),
            ("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,1,'Same invoice')", {}),
            ("""INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,:day,'[]','[]','[]','hash',:body,:day)""",
             {'day': day, 'body': 'https://files.example/public/documents/' + 'a' * 43}),
        ))
        review = await compare('review')
        review_path = '/api/review'
        self.assertEqual((await self.asgi(review_path, {}, {**browser, 'cookie': ''}, method='GET'))[0], 401)
        self.assertEqual((await self.asgi(review_path, {}, {**browser, 'host': 'invalid.test'}, method='GET'))[0], 403)
        with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
            conn.request('GET', review_path, headers=legacy)
            reply = conn.getresponse()
            self.assertEqual(await self.asgi(review_path, {}, browser, method='GET'),
                             (reply.status, json.loads(reply.read())))
        self.assertEqual([entry['term_id'] for entry in review['items']], [1])
        term = review['items'][0]
        self.assertEqual(term['field_provenance']['category']['source_chat_id'], 1)
        self.assertEqual(term['reasons'], [
            'identity_review', 'multiple_sources_review', 'message_versions_review',
            'invoice_review', 'invoice_document_review',
        ])
        self.assertEqual([item['id'] for item in review['documents']], [2, 1])
        self.assertEqual([item['request_id'] for item in review['requests']], [1])
        self.assertEqual(len(review['document_issues']), 1)

        status = await compare('status')
        self.assertEqual(await compare('list'), status)
        self.assertEqual(status['open_reviews'], {
            'items': 1, 'documents': 2, 'requests': 1, 'document_issues': 1, 'total': 5,
        })
        self.assertIs(status['coverage'][0]['data']['complete'], False)
        self.assertEqual(status['chats'][0]['platform'], 'telegram')
        self.assertIn('[скрыто]', status['blocks'][0]['text'])

        terms['field_provenance']['category']['quote'] = 'invalid quote'
        await self._seed_offer_projection_rows((
            ('UPDATE terms SET data=:terms WHERE id=1', {'terms': json.dumps(terms)}),
        ))
        review = await compare('review')
        self.assertIn('invalid_field_provenance_review', review['items'][0]['reasons'])

    async def test_v13_coverage_migration_is_atomic_and_preserves_roles(self):
        from sqlalchemy.exc import SQLAlchemyError

        schema = 'test_v13_coverage_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            async with engine.begin() as conn:
                for migrate in self.migration.MIGRATIONS[:13]:
                    await migrate(conn)
                await conn.execute(text("INSERT INTO chats(name,recipient) VALUES ('Existing recipient',1)"))
                await conn.execute(text(
                    'ALTER TABLE platform_schema_version ADD CONSTRAINT halt_v14 CHECK (version < 14)'
                ))
            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 13)
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('coverage')")))
                await conn.execute(text('ALTER TABLE platform_schema_version DROP CONSTRAINT halt_v14'))
            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM coverage')), 0)
                self.assertEqual(await conn.scalar(text('SELECT recipient FROM chats')), 1)
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_v12_risk_migration_is_atomic_and_preserves_existing_blocks(self):
        from sqlalchemy.exc import SQLAlchemyError

        schema = 'test_v12_risk_' + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(make_url(os.environ['PG_SLICE_TEST_URL']), hide_parameters=True,
                                     connect_args={'server_settings': {'search_path': schema}})
        try:
            async with engine.begin() as conn:
                for migrate in self.migration.MIGRATIONS[:12]:
                    await migrate(conn)
                await conn.execute(text("INSERT INTO chats(name) VALUES ('Existing chat')"))
                await conn.execute(text("""
                    INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                    VALUES (1,'2026-11-19','[]','[]','[]','hash','Existing block','2026-11-19')
                """))
                await conn.execute(text(
                    'ALTER TABLE platform_schema_version ADD CONSTRAINT halt_v13 CHECK (version < 13)'
                ))
            with self.assertRaises(SQLAlchemyError):
                await self.migration.migrate(engine)
            async with engine.begin() as conn:
                self.assertEqual(await conn.scalar(text('SELECT version FROM platform_schema_version')), 12)
                self.assertIsNone(await conn.scalar(text("SELECT to_regclass('risk_decisions')")))
                await conn.execute(text('ALTER TABLE platform_schema_version DROP CONSTRAINT halt_v13'))
            await self.migration.migrate(engine)
            await self.migration.migrate(engine)
            async with engine.connect() as conn:
                await self.migration.check_schema(conn)
                self.assertEqual(await conn.scalar(text('SELECT count(*) FROM risk_decisions')), 0)
                self.assertEqual(await conn.scalar(text('SELECT text FROM blocks')), 'Existing block')
        finally:
            await engine.dispose()
            async with self.admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_pg_agent_invoice_relinks_and_reclassification_match_sqlite(self):
        day, _, _ = await self._configure_card_edit()
        auth = {'Authorization': 'Bearer ' + KEY}
        source_data = {'number': 'SOURCE', 'field_provenance': {
            'number': {'document_id': 1, 'operator_text': 'SOURCE'},
        }}
        target_data = {'number': 'TARGET', 'amount': '73.00', 'currency': 'RUB'}
        await self._seed_offer_projection_rows((
            ("""INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (1,1,:source,:day),(1,1,:target,:day),(2,1,'{}',:day)""",
             {'source': trading.canonical(source_data), 'target': trading.canonical(target_data), 'day': day}),
            ("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,1,'Initial source')", {}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                VALUES (1,1,'Original','doc.pdf','sha','verified')""", {}),
            ("INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (1,'invoice',1)", {}),
            ("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('document_issue',1,'open',:issue,:day)""",
             {'issue': trading.canonical({'invoice_id': 2, 'company_id': 1, 'name': 'missing.pdf',
                                          'reason': 'missing', 'path': None}), 'day': day}),
            ("""INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,:day,:block_items,'[]','[]','fixture','Synthetic',:day)""", {'day': day, 'block_items': trading.canonical([{'term_id': 1}])}),
        ))

        async def execute(command, payload, key, status=200):
            return await self.compare('/agent/v1/execute', {'command': command, 'payload': payload},
                                      {**auth, 'Idempotency-Key': 'test-invoice-' + key}, status)

        async def version(entity):
            result = await self.compare('/agent/v1/query', {'command': 'entity-version',
                'payload': {'entity': entity, 'id': 1}}, auth, 200)
            return result['version']

        common = {'reason': 'Synthetic evidence', 'source': 'Local test'}
        with patch('trading.now', return_value='2026-11-19T12:00:00+01:00'):
            doc = {**common, 'document_id': 1, 'invoice_id': 2, 'expected_version': await version('document')}
            await execute('invoice-link-document', doc, 'relink-doc-provenance-deny', 422)
            await execute('invoice-link-document', {**doc, 'invoice_id': 3}, 'relink-doc-company-deny', 422)
            await execute('invoice-update', {'invoice_id': 1, 'expected_version': await version('invoice'),
                'reason': 'Test evidence cleared', 'data': {'field_provenance': {'number': None}}}, 'relink-clear-provenance')
            linked = await execute('invoice-link-document', doc, 'relink-doc-success')
            self.assertEqual(linked, {'document_id': 1, 'previous_invoice_id': 1, 'invoice_id': 2, 'status': 'unverified'})
            self.assertEqual(await execute('invoice-link-document', doc, 'relink-doc-success'), linked)
            await execute('invoice-link-document', doc, 'relink-doc-stale', 409)
            offer = {**common, 'term_id': 1, 'invoice_id': 2, 'expected_version': await version('offer')}
            await execute('invoice-link-offer', {**offer, 'invoice_id': 3}, 'relink-offer-company-deny', 422)
            await execute('invoice-link-offer', {**offer, 'invoice_id': 1}, 'relink-offer-same-deny', 422)
            link = await execute('invoice-link-offer', offer, 'relink-offer-success')
            self.assertEqual(link, {'offer_id': 1, 'previous_invoice_id': 1, 'invoice_id': 2})
            await execute('invoice-link-offer', offer, 'relink-offer-stale', 409)
            shown = await self.compare('/agent/v1/query', {'command': 'invoice-show', 'payload': {'invoice_id': 2}}, auth, 200)
            self.assertEqual(len(shown['issues']), 1)
            payload = {**common, 'term_id': 1, 'expected_version': await version('offer'), 'dismiss_issue_ids': [shown['issues'][0]['id']],
                       'issue_reason': 'Not relevant after reclassification', 'source_condition': 'строительные материалы'}
            await execute('invoice-offer-to-company', {**payload, 'dismiss_issue_ids': [999]}, 'reclass-unknown-issue', 422)
            await execute('invoice-offer-to-company', {**payload, 'source_condition': 'wrong words'}, 'reclass-wrong-quote', 422)
            result = await execute('invoice-offer-to-company', payload, 'reclass-success')
            self.assertEqual(result, {'offer_id': 1, 'term_id': 1, 'previous_invoice_id': 2,
                                      'offer_type': 'company', 'affected_block_ids': [1], 'invoice_retained': True})
            self.assertEqual(await execute('invoice-offer-to-company', payload, 'reclass-success'), result)
            await execute('invoice-offer-to-company', payload, 'reclass-stale', 409)
        audit = 'SELECT entity,entity_id,action,data FROM history ORDER BY id'
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            expected = db.execute(audit).fetchall()
        async with self.sessions() as db:
            self.assertEqual([tuple(row) for row in await db.execute(text(audit))], expected)

    async def _invoke_pg_cli(self, pg_root, command, payload, *, ok=True, fixed_time=None):
        import io
        from contextlib import redirect_stdout
        import platform_pg_cli

        def create_local_database(url):
            engine = create_async_engine(url, hide_parameters=True,
                                         connect_args={'server_settings': {'search_path': self.schema}})
            return engine, async_sessionmaker(engine, expire_on_commit=False)

        def invoke(command, payload):
            stdout = io.StringIO()
            clock = patch('trading.now', return_value=fixed_time) if fixed_time else patch('trading.now', wraps=trading.now)
            with patch.dict(os.environ, {'DATABASE_URL': os.environ['PG_SLICE_TEST_URL']}), \
                 patch('platform_database.create_database', create_local_database), \
                 patch('sys.stdin', io.StringIO(json.dumps(payload))), redirect_stdout(stdout), clock:
                result = platform_pg_cli.main(['--root', str(pg_root), command])
            return result, json.loads(stdout.getvalue())

        code, body = await asyncio.to_thread(invoke, command, payload)
        self.assertEqual(code, 0 if ok else 1, body)
        self.assertIs(body['ok'], ok)
        return body

    async def test_pg_cli_read_and_coverage_match_sqlite(self):
        day, browser, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        await self._seed_offer_projection_rows((
            ("INSERT INTO chats(id,name,recipient) VALUES (20,'CLI receiver',1)", {}),
            ("UPDATE companies SET inn='7707083893',inn_status='unverified' WHERE id=1", {}),
            ("""INSERT INTO invoices(company_id,message_id,data,created_at)
                VALUES (1,1,'{"number":"42"}',:day)""", {'day': day}),
        ))

        async def pg(command, payload, *, ok=True):
            return await self._invoke_pg_cli(pg_root, command, payload, ok=ok)

        self.assertEqual(await pg('init', {}), {'ok': True, 'schema_version': self.migration.VERSION})
        for command, payload in (
            ('search', {'date': day}), ('review', {}), ('status', {}), ('list', {}), ('history', {}),
            ('invoice-show', {'invoice_id': 1}), ('coverage', {'chat_id': 20}),
        ):
            self.assertEqual(await pg(command, payload), self.cli(command, payload), command)
        coverage = {'chat_id': 20, 'record': {'complete': False, 'source': 'Observed'}}
        fresh = await pg('coverage', coverage)
        old = self.cli('coverage', coverage)
        self.assertEqual([{k: v for k, v in record.items() if k != 'recorded_at'} for record in fresh['records']],
                         [{k: v for k, v in record.items() if k != 'recorded_at'} for record in old['records']])
        self.assertEqual(fresh['warning'], old['warning'])
        self.assertEqual(fresh, await pg('coverage', {'chat_id': 20}))

        task = (await self.asgi('/api/tasks?date='+day+'&chat_id=20', {}, browser, method='GET'))[1]['tasks'][0]
        old_task = self.cli('tasks', {'chat_id': 20, 'date': day})['items'][0]
        self.assertEqual(task['status'], 'pending')
        self.assertEqual(task['version'], old_task['version'])
        draft = {'chat_id': 20, 'date': day, 'task_ids': [task['id']], 'versions': {str(task['id']): task['version']}}
        status, block = await self.asgi('/api/blocks', draft, browser)
        self.assertEqual(status, 200, block)
        block_id = block['id']
        self.assertEqual(block_id, self.cli('web-prepare', draft)['id'])
        self.assertEqual(await pg('web-block', {'block_id': block_id}), self.cli('web-block', {'block_id': block_id}))
        for command, payload in (
            ('web-block', {}), ('coverage', {'chat_id': 20, 'record': False}),
            ('coverage', {'chat_id': 0}), ('check-draft', {'block_id': 1}), ('other-command', {}),
        ):
            self.assertEqual(await pg(command, payload, ok=False), self.cli(command, payload, ok=False))
        self.assertEqual(await pg('review', [], ok=False),
                         {'ok': False, 'error': 'JSON input must be an object', 'code': 'ValueError'})

    async def test_pg_agent_document_classification_matches_sqlite(self):
        day, _, _ = await self._configure_card_edit()
        await self._seed_offer_projection_rows((
            ("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,'{}',:day),(2,1,'{}',:day)", {'day': day}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                VALUES (1,1,'Invoice','invoice.pdf','sha','verified'),
                       (1,1,'Company','company.pdf','sha','verified'),
                       (1,1,'Sent','sent.pdf','sha','verified')""", {}),
            ("""INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,:day,'[]','[]','[]','fixture','Synthetic',:day)""", {'day': day}),
            ('INSERT INTO sends(block_id,document_id,recorded_at) VALUES (1,3,:day)', {'day': day}),
        ))

        async def execute(payload, key, status=200):
            return await self.compare('/agent/v1/execute', {'command': 'document-classify', 'payload': payload},
                {'Authorization': 'Bearer ' + KEY, 'Idempotency-Key': 'classify-doc-test-' + key}, status)

        invoice = {'document_id': 1, 'invoice_id': 1, 'classification': 'invoice',
                   'reason': 'Local fixture evidence', 'source': 'Synthetic'}
        with patch('trading.now', return_value='2026-11-19T12:00:00+01:00'):
            await execute({**invoice, 'invoice_id': 2}, 'cross-company', 422)
            await execute({**invoice, 'document_id': 3}, 'already-sent', 422)
            await execute({**invoice, 'classification': 'company'}, 'company-with-invoice', 422)
            self.assertEqual((await execute(invoice, 'invoice-success'))['status'], 'unverified')
            company = {**invoice, 'document_id': 2, 'classification': 'company', 'invoice_id': None}
            self.assertEqual((await execute(company, 'company-success'))['status'], 'verified')
            self.assertEqual((await execute(invoice, 'invoice-success'))['status'], 'unverified')
            await execute(invoice, 'invoice-now-classified', 422)
        query = "SELECT entity_id,data FROM history WHERE entity='document' AND action='classification' ORDER BY id"
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            baseline = db.execute(query).fetchall()
        async with self.sessions() as db:
            self.assertEqual([tuple(row) for row in await db.execute(text(query))], baseline)

    async def test_pg_agent_lifecycle_matches_sqlite_and_preserves_replacement_source(self):
        day, _, _ = await self._configure_card_edit()
        auth = {'Authorization': 'Bearer ' + KEY}

        async def version(identifier=1):
            payload = {'command': 'entity-version', 'payload': {'entity': 'term', 'id': identifier}}
            return (await self.compare('/agent/v1/query', payload, auth, 200))['version']

        async def execute(payload, key, status=200):
            return await self.compare('/agent/v1/execute', {'command': 'update', 'payload': payload},
                                      {**auth, 'Idempotency-Key': 'test-lifecycle-' + key}, status)

        reason = 'Synthetic operation evidence'
        with patch('trading.now', return_value='2026-11-19T12:00:00+01:00'):
            payload = {'term_id': 1, 'reason': reason, 'action': 'withdraw', 'expected_version': await version()}
            self.assertEqual(await execute(payload, 'withdraw'), {'term_id': 1, 'new_term_id': None})
            self.assertEqual(await execute(payload, 'withdraw'), {'term_id': 1, 'new_term_id': None})
            await execute(payload, 'stale-withdraw', 409)
            reopen = {**payload, 'action': 'reopen', 'expected_version': await version()}
            await execute(reopen, 'source-absent', 422)
            self.assertEqual(await execute({**reopen, 'source': 'Fixture'}, 'reopen'), {'term_id': 1, 'active': True})
            replacement = {**payload, 'action': 'replace', 'expected_version': await version(),
                           'terms': {'category': 'строительные материалы', 'rate': '3,5',
                                     'field_provenance': {'category': {'message_id': 1, 'quote': 'строительные материалы'}}}}
            invalid = {**replacement, 'terms': {**replacement['terms'],
                'field_provenance': {'category': {'message_id': 1, 'quote': 'unrelated quote'}}}}
            await execute(invalid, 'unknown-quote', 422)
            self.assertEqual(await execute(replacement, 'replace'), {'term_id': 1, 'new_term_id': 2})
            await execute({**reopen, 'source': 'Fixture', 'expected_version': await version()}, 'replaced-reopen', 422)
            self.assertTrue(await version(2))
        for sql in ('SELECT id,active,data,previous_id FROM terms ORDER BY id',
                    "SELECT action,data FROM history WHERE entity='term' ORDER BY id"):
            with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
                expected = db.execute(sql).fetchall()
            async with self.sessions() as db:
                self.assertEqual([tuple(row) for row in await db.execute(text(sql))], expected)

    async def test_pg_agent_identity_document_review_request_classification_match_sqlite(self):
        day, _, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        content = b'Synthetic company attachment'
        for root in (self.root, pg_root):
            (root / 'identity.pdf').write_bytes(content)
        await self._seed_offer_projection_rows((
            ("UPDATE companies SET inn='7736050003',inn_status='verified' WHERE id=2", {}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                VALUES (1,1,'Identity attachment','identity.pdf',:sha,'unverified')""", {'sha': trading.sha(content)}),
            ('INSERT INTO requests(message_id,data) VALUES (1,:data)', {'data': trading.canonical({'text': 'Synthetic request', 'term_id': 1})}),
            ("INSERT INTO chats(name) VALUES ('Other chat')", {}),
            ("""INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
                VALUES (1,:day,:items,'[]','[]','fixture','Synthetic',:day),
                       (2,:day,'[]','[]','[]','fixture','Synthetic',:day)""",
             {'day': day, 'items': trading.canonical([{'term_id': 1}])}),
        ))
        auth = {'Authorization': 'Bearer ' + KEY}

        async def version(entity):
            command = {'command': 'entity-version', 'payload': {'entity': entity, 'id': 1}}
            return (await self.compare('/agent/v1/query', command, auth, 200))['version']

        async def execute(payload, key, status=200):
            return await self.compare('/agent/v1/execute', {'command': 'update', 'payload': payload},
                                      {**auth, 'Idempotency-Key': 'test-identities-' + key}, status)

        confirmation = {'confirmation_kind': 'user', 'confirmation_source': 'Synthetic customer evidence'}
        reason = 'Local test decision'
        await execute({'action': 'unknown'}, 'unknown-action', 422)
        with patch('trading.now', return_value='2026-11-19T12:00:00+01:00'):
            identity = {'action': 'company_identity', 'company_id': 1, 'inn': '7707083893',
                        'inn_status': 'verified', 'reason': reason, 'expected_version': await version('company')}
            await execute(identity, 'no-evidence', 422)
            await execute({**identity, **confirmation, 'inn': '7736050003'}, 'duplicate-company', 422)
            approved = await execute({**identity, **confirmation}, 'verified-company')
            self.assertEqual(approved['inn_status'], 'verified')
            await execute({**identity, **confirmation}, 'stale-company', 409)

            document = {**confirmation, 'action': 'document_review', 'document_id': 1, 'status': 'verified',
                        'expected_version': await version('document'), 'document_inn': '7707083893', 'reason': reason}
            await execute({**document, 'document_inn': 'wrong'}, 'wrong-doc-owner', 422)
            for root in (self.root, pg_root):
                (root / 'identity.pdf').write_bytes(b'tampered')
            await execute(document, 'changed-content', 422)
            for root in (self.root, pg_root):
                (root / 'identity.pdf').write_bytes(content)
            reviewed = await execute(document, 'verified-attachment')
            self.assertEqual(reviewed['status'], 'verified')
            self.assertEqual(await execute(document, 'verified-attachment'), reviewed)

            current = await version('company')
            demote = {**identity, 'inn_status': 'missing', 'inn': None, 'expected_version': current}
            self.assertEqual((await execute(demote, 'demote-company'))['inn_status'], 'missing')
            await execute({**document, 'expected_version': await version('document')}, 'demoted-doc-owner', 422)
            request = {'action': 'request_classification', 'request_id': 1, 'kind': 'clarification',
                       'block_id': 1, 'reason': reason, 'expected_version': await version('request')}
            await execute({**request, 'block_id': 2}, 'other-chat-request', 422)
            await execute({**request, 'kind': 'typo'}, 'unknown-request-kind', 422)
            classified = await execute(request, 'request-classified')
            self.assertEqual(classified['data']['term_id'], 1)
            self.assertEqual(classified['data']['block_id'], 1)
            clear = await execute({**request, 'block_id': None, 'term_id': None,
                                   'expected_version': await version('request')}, 'request-clear-links')
            self.assertEqual(clear['data'], {'text': 'Synthetic request', 'kind': 'clarification'})

        for sql in ("SELECT id,status FROM documents ORDER BY id",
                    "SELECT entity,action,data FROM history WHERE entity IN ('company','document','request') ORDER BY id"):
            with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
                baseline = db.execute(sql).fetchall()
            async with self.sessions() as db:
                self.assertEqual([tuple(row) for row in await db.execute(text(sql))], baseline)

    async def test_pg_cli_write_batches_match_sqlite_and_keep_original_attachment(self):
        day, _, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        attachment = self.root.parent / 'external-source.pdf'
        attachment.write_bytes(b'Unmodified original attachment')
        await self._seed_offer_projection_rows((
            ("UPDATE companies SET inn='7707083893',inn_status='unverified' WHERE id=1", {}),
        ))

        async def compare(command, payload, *, ok=True):
            pg = await self._invoke_pg_cli(pg_root, command, payload, ok=ok)
            self.assertEqual(pg, self.cli(command, payload, ok=ok), command)
            return pg

        receiver = await compare('chat', {'name': 'CLI receiver', 'platform': 'telegram'})
        chat_id = receiver['chat_id']
        await compare('chat-platform', {'chat_id': chat_id, 'platform': 'whatsapp', 'reason': 'Correction'})
        await compare('chat-visibility', {'chat_id': chat_id, 'hidden': True})
        await compare('chat-visibility', {'chat_id': chat_id, 'hidden': False})
        await compare('recipient', {'chat_id': chat_id, 'enabled': True, 'reason': 'Confirmed'})
        await compare('company-vat', {
            'company_id': 1, 'date': day, 'value': '22%', 'status': 'user_confirmed', 'source': 'Operator',
        })
        await compare('pricing', {'term_id': 1, 'markup': '0.60', 'reason': 'Confirmed', 'source': 'Operator'})
        await compare('pricing', {'term_id': -1, 'markup': '1', 'reason': 'Missing', 'source': 'Operator'}, ok=False)
        self.assertTrue((await compare('verify', {}))['valid'])

        queue = await compare('tasks', {'chat_id': chat_id, 'date': day})
        self.assertEqual(await compare('plan', {'chat_id': chat_id, 'date': day}), queue)
        task = queue['items'][0]
        self.assertEqual(task['status'], 'pending')
        block = await compare('web-prepare', {
            'chat_id': chat_id, 'date': day, 'task_ids': [task['id']],
            'versions': {str(task['id']): task['version']},
        })
        confirmation = {
            'block_id': block['id'], 'version': block['version'], 'task_ids': [task['id']],
            'operation_id': 'cli-confirmation-0001', 'actual_text': 'Recorded test text', 'actual_time': '10:30',
        }
        sent = await compare('web-confirm', confirmation)
        self.assertEqual(await compare('web-confirm', confirmation), sent)
        await compare('correction', {'send_id': sent['id'], 'reason': 'Wrong mark', 'cancels': True})

        input_data = {'chat_id': chat_id, 'date': '2026-11-18', 'source_id': 'cli-original',
                      'text': 'Retained source', 'source_file': str(attachment), 'source_heading': 'Heading'}
        pg = await self._invoke_pg_cli(pg_root, 'ingest', input_data)
        old = self.cli('ingest', input_data)
        for key in ('path', 'source_copy_path'):
            self.assertEqual((pg_root / pg[key]).read_bytes(), (self.root / old[key]).read_bytes())
        comparable = {key: value for key, value in pg.items() if key not in ('path', 'source_copy_path')}
        self.assertEqual(comparable, {key: value for key, value in old.items() if key not in ('path', 'source_copy_path')})
        self.assertEqual(attachment.read_bytes(), b'Unmodified original attachment')
        self.assertTrue((await compare('ingest', input_data))['duplicate'])

        submitted = {'message_id': pg['message_id'], 'offers': [
            {'company_id': 2, 'terms': [{'category': 'Software', 'rate': '5', 'scope_confirmed': True}]}
        ]}
        self.assertTrue((await compare('import', {**submitted, 'preview': 1}))['preview'])
        await compare('import', {**submitted, 'preview': None})
        self.assertTrue((await compare('verify', {}))['valid'])
        self.assertTrue((pg_root / pg['source_copy_path']).is_file())

        failure = {**input_data, 'source_id': 'failed-staging', 'text': 'Will roll back'}
        before = set(pg_root.rglob('*.*'))
        async with self.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE history ADD CONSTRAINT reject_ingest CHECK (action <> 'ingest') NOT VALID"))
        failed = await self._invoke_pg_cli(pg_root, 'ingest', failure, ok=False)
        self.assertEqual(failed['error'], 'Ошибка PostgreSQL')
        self.assertEqual(set(pg_root.rglob('*.*')), before)

        orphan = Path('дни') / ('a' * 32 + '.pdf')
        for root in (self.root, pg_root):
            (root / orphan).parent.mkdir(exist_ok=True)
            (root / orphan).write_bytes(b'Orphan fixture')
        verification = await compare('verify', {})
        self.assertFalse(verification['valid'])
        self.assertEqual(verification['orphans'], [str(orphan)])

    async def test_pg_cli_risk_approval_and_invoice_review_match_sqlite(self):
        from platform_pg_invoices import review
        from platform_pg_risk_decisions import approve, apply_decisions
        from platform_pg_risks import reasons

        day, _, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        await self._seed_offer_projection_rows((
            ("UPDATE companies SET inn='7707083893',inn_status='unverified' WHERE id=1", {}),
            ("INSERT INTO chats(name,recipient) VALUES ('Prior recipient',1)", {}),
            ("""INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at)
                VALUES (2,'2026-11-18',1,'Past','past.txt','sha','2026-11-18')""", {}),
            ('INSERT INTO offers(company_id,message_id) VALUES (1,2)', {}),
            ("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,'{}',:day)", {'day': day}),
        ))
        payload = {'action': 'risk_decision', 'chat_id': 2, 'date': day, 'term_id': 1,
                   'reason': 'Synthetic past source reviewed'}
        review_payload = {'invoice_id': 1, 'source': 'Local fixture', 'reason': 'Synthetic review'}
        with patch('trading.now', return_value='2026-11-19T12:00:00+01:00'):
            with closing(web_core.connect(self.root)) as db:
                baseline = trading.execute(db, self.root, 'update', payload)
                invoice_result = trading.execute(db, self.root, 'invoice-review', review_payload)
                db.commit()
            async def approve_once():
                async with self.sessions.begin() as session:
                    return await approve(session, pg_root, payload)

            approvals = await asyncio.gather(approve_once(), approve_once(), return_exceptions=True)
            self.assertEqual([item for item in approvals if isinstance(item, dict)], [baseline])
            conflicts = [item for item in approvals if isinstance(item, ValueError)]
            self.assertEqual(len(conflicts), 1)
            self.assertRegex(str(conflicts[0]), 'cannot be overridden')
            result = baseline
            self.assertEqual(result['risk'], 'past_recipient_source_review')
            async with self.sessions.begin() as session:
                actual = await review(session, pg_root, review_payload)
                self.assertEqual(actual, invoice_result)
                projected = await apply_decisions(session, 2, day, await reasons(session, pg_root, 2, day))
                self.assertNotIn(result['risk'], projected[1])
                with self.assertRaisesRegex(ValueError, 'cannot be overridden'):
                    await approve(session, pg_root, payload)
                with self.assertRaisesRegex(ValueError, 'review source'):
                    await review(session, pg_root, {**review_payload, 'source': ''})
        sql = "SELECT entity,action,data FROM history WHERE entity IN ('risk_decision','invoice') ORDER BY id"
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            expected = db.execute(sql).fetchall()
        async with self.sessions() as session:
            self.assertEqual([tuple(row) for row in await session.execute(text(sql))], expected)

    async def test_pg_cli_resolves_document_issue_from_saved_path_or_existing_document(self):
        from uuid import UUID
        from platform_pg_updates import resolve_document_issue

        day, _, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        content = b'Synthetic saved attachment'
        sha = trading.sha(content)
        for root in (self.root, pg_root):
            (root / 'saved.pdf').write_bytes(content)
        issue = {'message_id': 1, 'company_id': 1, 'name': 'Saved document', 'classification': 'company',
                 'sha256': sha, 'path': 'saved.pdf'}
        await self._seed_offer_projection_rows((
            ("""INSERT INTO history(entity,entity_id,action,data,at)
                VALUES ('document_issue',NULL,'open',:data,:day),('document_issue',NULL,'open',:data,:day),
                       ('document_issue',NULL,'open',:data,:day)""", {'data': trading.canonical(issue), 'day': day}),
            ("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,'{}',:day)", {'day': day}),
        ))
        async with self.sessions() as db:
            identifiers = (await db.execute(text("SELECT id FROM history WHERE entity='document_issue' ORDER BY id"))).scalars().all()
        saved = []
        with patch('trading.now', return_value='2026-11-19T12:00:00+01:00'), patch('trading.uuid.uuid4', return_value=UUID(int=455)):
            first = {'issue_id': identifiers[0], 'reason': 'Fixture match'}
            with closing(web_core.connect(self.root)) as db:
                expected = trading.execute(db, self.root, 'document-issue-resolve', first)
                db.commit()
            async with self.sessions.begin() as db:
                actual = await resolve_document_issue(db, pg_root, first, saved)
                self.assertEqual(actual, expected)
                with self.assertRaisesRegex(ValueError, 'already resolved'):
                    await resolve_document_issue(db, pg_root, first, saved)
            self.assertEqual(len(saved), 1)
            self.assertEqual((pg_root / saved[0]).read_bytes(), content)
            self.assertEqual((self.root / saved[0]).read_bytes(), content)

            existing = {'issue_id': identifiers[1], 'reason': 'Already registered', 'document_id': expected['document_id']}
            async with self.sessions.begin() as db:
                with self.assertRaisesRegex(ValueError, 'classification mismatch'):
                    await resolve_document_issue(db, pg_root,
                        {**existing, 'classification': 'invoice', 'invoice_id': 1}, saved)
            with closing(web_core.connect(self.root)) as db:
                second = trading.execute(db, self.root, 'document-issue-resolve', existing)
                db.commit()
            async with self.sessions.begin() as db:
                self.assertEqual(await resolve_document_issue(db, pg_root, existing, saved), second)

            with patch('trading.uuid.uuid4', return_value=UUID(int=456)):
                external = pg_root.parent / 'external.pdf'
                external.write_bytes(b'newly available file')
                outside = {'issue_id': identifiers[2], 'reason': 'Recovered externally', 'path': str(external),
                           'classification': 'invoice', 'invoice_id': 1}
                with closing(web_core.connect(self.root)) as db:
                    third = trading.execute(db, self.root, 'document-issue-resolve', outside)
                    db.commit()
                async with self.sessions.begin() as db:
                    self.assertEqual(await resolve_document_issue(db, pg_root, outside, saved), third)
                self.assertEqual((pg_root / saved[-1]).read_bytes(), b'newly available file')
        sql = "SELECT entity,entity_id,action,data FROM history WHERE entity IN ('document','document_issue') ORDER BY id"
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            expected = db.execute(sql).fetchall()
        async with self.sessions() as db:
            self.assertEqual([tuple(row) for row in await db.execute(text(sql))], expected)

    async def test_pg_cli_document_registration_matches_sqlite_and_retains_unassigned_file(self):
        from uuid import UUID
        from platform_pg_updates import register_document

        day, _, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        original = self.root.parent / 'outside-card.pdf'
        original.write_bytes(b'local test file')
        await self._seed_offer_projection_rows((
            ("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,'{}',:day)", {'day': day}),
        ))
        company = {'message_id': 1, 'company_id': 1, 'classification': 'company', 'path': str(original), 'name': 'Ignored for classified files'}
        invoice = {**company, 'classification': 'invoice', 'invoice_id': 1}
        unresolved = {**company, 'company_id': None, 'name': 'Preserved unassigned file'}
        absent = {**company, 'path': None, 'name': 'Missing file', 'company_id': None}
        results = []
        tracked = []
        with patch('trading.now', return_value='2026-11-19T12:00:00+01:00'):
            for index, payload in enumerate((company, invoice, unresolved, absent), 101):
                with patch('trading.uuid.uuid4', return_value=UUID(int=index)):
                    with closing(web_core.connect(self.root)) as db:
                        expected = trading.execute(db, self.root, 'document', payload)
                        db.commit()
                    async with self.sessions.begin() as db:
                        result = await register_document(db, pg_root, payload, tracked)
                        self.assertEqual(result, expected)
                    results.append(result)
            async with self.sessions.begin() as db:
                with self.assertRaisesRegex(ValueError, 'invoice belongs'):
                    await register_document(db, pg_root, {**invoice, 'company_id': 2}, tracked)
        self.assertEqual(results[2]['reason'], 'company_unresolved')
        self.assertTrue(results[2]['file_saved'])
        self.assertEqual(results[3]['reason'], 'file_unavailable')
        self.assertFalse(results[3]['file_saved'])
        self.assertEqual(len(tracked), 3)
        for relative in tracked:
            self.assertEqual((self.root / relative).read_bytes(), (pg_root / relative).read_bytes())
        for sql in ('SELECT id,name,path,status FROM documents ORDER BY id',
                    'SELECT * FROM document_classification ORDER BY document_id',
                    "SELECT entity,entity_id,action,data FROM history WHERE entity IN ('document','document_issue') ORDER BY id"):
            with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
                expected = db.execute(sql).fetchall()
            async with self.sessions() as db:
                self.assertEqual([tuple(row) for row in await db.execute(text(sql))], expected)

    async def test_pg_cli_invoice_document_and_update_commands_match_sqlite(self):
        import subprocess
        import sys

        day, _, _ = await self._configure_card_edit()
        pg_root = self.root.parent / 'pg-card-edit'
        content = b'Invoice fixture attachment'
        for root in (self.root, pg_root):
            (root / 'relink.pdf').write_bytes(content)
        external = self.root.parent / 'external-invoice.pdf'
        external.write_bytes(content)
        fixed_time = '2026-11-19T09:00:00+00:00'

        def legacy(command, payload):
            program = "import trading; trading.now=lambda: " + repr(fixed_time) + "; trading.main()"
            response = subprocess.run(
                [sys.executable, '-c', program, '--root', str(self.root), '--db', 'registry.sqlite', command],
                input=json.dumps(payload), text=True, capture_output=True, timeout=20,
            )
            return json.loads(response.stdout)

        async def compare(command, payload, *, ok=True):
            result = await self._invoke_pg_cli(pg_root, command, payload, ok=ok, fixed_time=fixed_time)
            self.assertEqual(result, legacy(command, payload), command)
            return result

        first = await compare('invoice-create', {
            'company_id': 1, 'message_id': 1, 'data': {'number': 'Old', 'amount': '100.00'}, 'reason': 'Input',
        })
        second = await compare('invoice-create', {
            'company_id': 1, 'message_id': 1, 'data': {'number': 'New', 'amount': '200.00'}, 'reason': 'Input',
        })
        await self._seed_offer_projection_rows((
            ("""INSERT INTO invoice_offers(offer_id,invoice_id,reason)
                VALUES (1,:invoice,'Legacy association')""", {'invoice': first['invoice_id']}),
            ("""INSERT INTO documents(message_id,company_id,name,path,sha256)
                VALUES (1,1,'Relink','relink.pdf',:digest)""", {'digest': trading.sha(content)}),
            ("""INSERT INTO requests(message_id,data) VALUES (1,'{"kind":"ambiguous","text":"Evidence"}')""", {}),
        ))
        await compare('invoice-update', {'invoice_id': first['invoice_id'], 'data': {'number': 'Corrected'}, 'reason': 'Full replacement'})
        invoice = await compare('invoice-show', {'invoice_id': first['invoice_id']})
        self.assertNotIn('amount', invoice['invoice'])
        await compare('document-classify', {
            'document_id': 1, 'classification': 'invoice', 'invoice_id': first['invoice_id'],
            'reason': 'Classified', 'source': 'Operator',
        })
        await compare('invoice-review', {'invoice_id': first['invoice_id'], 'reason': 'Checked', 'source': 'Operator'})
        await compare('invoice-link-document', {
            'document_id': 1, 'invoice_id': second['invoice_id'], 'reason': 'Relinked', 'source': 'Operator',
        })
        await compare('invoice-link-offer', {
            'term_id': 1, 'invoice_id': second['invoice_id'], 'reason': 'Relinked', 'source': 'Operator',
        })
        await compare('invoice-offer-to-company', {'term_id': 1, 'reason': 'Corrected type', 'source': 'Operator'})

        issue = await compare('document', {'message_id': 1, 'company_id': 1, 'name': 'Missing copy', 'classification': 'company'})
        bad_resolution = {'issue_id': issue['document_issue_id'], 'company_id': 99}
        self.assertEqual((await compare('document-issue-resolve', bad_resolution, ok=False))['error'],
                         'resolution reason required')
        await compare('document-issue-resolve', {'issue_id': issue['document_issue_id'],
                                                'path': str(external), 'reason': 'Received file', 'classification': 'company'})
        self.assertEqual((await compare('document-issue-resolve', bad_resolution, ok=False))['error'],
                         'issue already resolved')
        loaded = {'message_id': 1, 'company_id': 1, 'path': str(external), 'classification': 'company'}
        pg = await self._invoke_pg_cli(pg_root, 'document', loaded)
        old = self.cli('document', loaded)
        self.assertEqual((pg_root / pg.pop('path')).read_bytes(), (self.root / old.pop('path')).read_bytes())
        self.assertEqual(pg, old)
        await compare('update', {
            'action': 'batch', 'decisions': [
                {'action': 'request_classification', 'request_id': 1, 'kind': 'request',
                 'reason': 'Confirmed intent', 'decision_confirmed': True},
                {'action': 'withdraw', 'term_id': 1, 'reason': 'Withdrawn', 'decision_confirmed': True},
            ],
        })
        await compare('update', {'action': 'reopen', 'term_id': 1, 'reason': 'Reopened', 'source': 'Operator'})
        await compare('update', {'action': 'risk_decision', 'chat_id': 99, 'date': day, 'term_id': 1, 'reason': 'Missing chat'}, ok=False)

    async def test_pg_standalone_card_write_routes_match_sqlite(self):
        day, browser, legacy = await self._configure_card_edit()

        async def current():
            status, result = await self.asgi('/api/search?date='+day, {}, browser, method='GET')
            self.assertEqual(status, 200, result)
            return result['results'][0]

        async def post(action, fields, status=200, item=None, term_id=1):
            item = item if item is not None else await current()
            payload = {'date': day, 'version': item['version'], **fields}
            path = f'/api/terms/{term_id}/' + action
            result = await self.asgi(path, payload, browser)
            with closing(http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
                conn.request('POST', path, json.dumps(payload), {'Content-Type': 'application/json', **legacy})
                reply = conn.getresponse()
                self.assertEqual(result, (reply.status, json.loads(reply.read())))
            self.assertEqual(result[0], status, result)
            return result[1]

        with patch('trading.now', return_value='2026-11-19T12:00:00+01:00'):
            await post('invoice', {'fields': {'number': 'not an invoice'}}, 409)
            initial = await current()
            invoice = (await post('offer-type', {'offer_type': 'invoice'}))['item']
            invoice_id = invoice['invoice']['id']
            await post('offer-type', {'offer_type': 'invoice'}, 409)
            await post('invoice', {'fields': {'amount': '30,50', 'currency': 'RUB'}}, 409, item=initial)
            edited = (await post('invoice', {'fields': {'amount': '30,50', 'currency': 'RUB'}}))['item']
            self.assertEqual(edited['invoice']['amount'], '30.50')
            self.assertEqual((await post('invoice', {'fields': {'amount': '30.50'}}))['item'], edited)
            restored = (await post('offer-type', {'offer_type': 'company'}))['item']
            self.assertIsNone(restored['invoice'])
            self.assertEqual((await post('offer-type', {'offer_type': 'invoice'}))['item']['invoice']['id'], invoice_id)

            data = await current()
            review = {'accepted': True, 'revision': data['operator_review']['revision']}
            self.assertTrue((await post('review', review))['accepted'])
            await post('review', review, 409)
            await post('review', {'accepted': False, 'revision': (await current())['operator_review']['revision']})
            await post('vat-classification', {'vat_condition': 'invalid'}, 409)
            changed = (await post('vat-classification', {'vat_condition': 'НДС 10%'}))['item']
            self.assertEqual(changed['vat_condition']['value'], 'НДС 10%')
            field = {'revision': changed['public_text']['revision'], 'fields': {'subject': 'Тестовое назначение'}}
            await post('client-fields', {**field, 'revision': 999}, 409)
            self.assertEqual((await post('client-fields', field))['item']['client_fields']['subject'], 'Тестовое назначение')
            groups = [web_core.product_groups()[0]]
            classification = {'groups': groups, 'groups_changed': True, 'color': 'yellow', 'color_changed': True}
            await post('classification', {**classification, 'groups': ['invalid']}, 409)
            self.assertEqual((await post('classification', classification))['item']['terms']['groups'], groups)
            comment = {'revision': (await current())['client_comment']['revision'], 'text': 'Комментарий'}
            saved = await post('client-comment', comment)
            self.assertEqual(saved['text'], 'Комментарий')
            await post('client-comment', comment, 409)
            self.assertEqual((await post('client-comment', {'revision': saved['revision'], 'text': ' '}))['text'], '')
            for invalid_id in (-(2**63)-1, 2**63):
                for action, fields in (
                    ('offer-type', {'offer_type': 'company'}),
                    ('review', {'accepted': True, 'revision': None}),
                    ('vat-classification', {'vat_condition': 'НДС 10%'}),
                    ('classification', classification),
                ):
                    await post(action, fields, 409, term_id=invalid_id)

    async def test_pg_agent_concurrent_invoice_updates_match_sqlite(self):
        day, _, _ = await self._configure_card_edit()
        auth = {'Authorization': 'Bearer ' + KEY}
        await self._seed_offer_projection_rows((
            ("INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (1,1,'{}',:day)",
             {'day': day}),
        ))
        entity = {'command': 'entity-version', 'payload': {'entity': 'invoice', 'id': 1}}
        version = (await self.compare('/agent/v1/query', entity, auth, 200))['version']
        requests = [
            ({'command': 'invoice-update', 'payload': {
                'invoice_id': 1, 'reason': 'Concurrent audit fixture', 'expected_version': version,
                'data': {'subject': subject},
            }}, {**auth, 'Idempotency-Key': 'audit-invoice-write-' + str(number)})
            for number, subject in enumerate(('First edit', 'Second edit'))
        ]
        path = '/agent/v1/execute'
        old = await asyncio.gather(*(asyncio.to_thread(self.legacy, path, body, headers)
                                     for body, headers in requests))
        new = await asyncio.gather(*(self.asgi(path, body, {key.lower(): value for key, value in headers.items()})
                                     for body, headers in requests))
        self.assertEqual(sorted(old, key=lambda result: result[0]), sorted(new, key=lambda result: result[0]))
        self.assertEqual(sorted(status for status, _ in new), [200, 409])
        audit = "SELECT COUNT(*) FROM history WHERE entity='invoice' AND action='update'"
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            self.assertEqual(db.execute(audit).fetchone()[0], 1)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text(audit)), 1)

    async def test_owned_database_lifespan_checks_schema_and_disposes_in_both_apps(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import fastapi_search
        import platform_pg_api

        factories = (
            lambda engine: fastapi_search.create_app(self.root, 18765, pg_sessions=self.sessions,
                                                    owned_engine=engine),
            lambda engine: platform_pg_api.create_app(self.sessions, owned_engine=engine),
        )
        for factory in factories:
            owned = SimpleNamespace(dispose=AsyncMock())
            app = factory(owned)
            async with app.router.lifespan_context(app):
                owned.dispose.assert_not_awaited()
            owned.dispose.assert_awaited_once()

        async with self.engine.begin() as connection:
            await connection.execute(text('UPDATE platform_schema_version SET version=999'))
        for factory in factories:
            owned = SimpleNamespace(dispose=AsyncMock())
            app = factory(owned)
            with self.assertRaises(self.migration.SchemaError):
                async with app.router.lifespan_context(app):
                    self.fail('Application started with an incompatible schema')
            owned.dispose.assert_awaited_once()

    async def test_pg_confirm_can_run_while_another_recipient_creates_a_task(self):
        import platform_pg_queue

        day, browser, _ = await self._configure_card_edit()
        await self._seed_offer_projection_rows((
            ("INSERT INTO chats(id,name,recipient) VALUES (20,'Recipient A',1),(21,'Recipient B',1)", {}),
            ("UPDATE companies SET inn='7707083893',inn_status='unverified' WHERE id=1", {}),
        ))
        status, queue = await self.asgi('/api/tasks?date='+day+'&chat_id=21', {}, browser, method='GET')
        self.assertEqual(status, 200, queue)
        task = queue['tasks'][0]
        status, block = await self.asgi('/api/blocks', {
            'chat_id': 21, 'date': day, 'task_ids': [task['id']],
            'versions': {str(task['id']): task['version']},
        }, browser)
        self.assertEqual(status, 200, block)
        async with self.sessions.begin() as session:
            # Keep the foreign-key lock acquired when a task references this term.
            await platform_pg_queue.sync_tasks(session, 20, day)
            async with asyncio.timeout(3):
                status, recorded = await self.asgi(f"/api/blocks/{block['id']}/send", {
                    'operation_id': 'parallel-foreign-key-check',
                    'version': block['version'], 'task_ids': [task['id']],
                }, browser)
            self.assertEqual(status, 200, recorded)

    async def test_pg_agent_write_uses_one_session_and_checks_schema_before_key(self):
        import platform_pg_api

        opened = 0

        def factory():
            nonlocal opened
            opened += 1
            return self.sessions()

        self.app = platform_pg_api.create_app(factory)
        payload = {'command': 'chat', 'payload': {'name': 'One write session'}}
        auth = {'authorization': 'Bearer ' + KEY}
        path = '/agent/v1/execute'
        valid = {**auth, 'idempotency-key': 'one-write-session-001'}
        created = await self.asgi(path, payload, valid)
        self.assertEqual(created[0], 200)
        self.assertEqual(opened, 1)
        self.assertEqual(await self.asgi(path, payload, valid), created)
        self.assertEqual(opened, 2)
        self.assertEqual((await self.asgi(path, payload, auth))[0], 422)
        self.assertEqual(opened, 3)
        async with self.engine.begin() as connection:
            await connection.execute(text('UPDATE platform_schema_version SET version=999'))
        self.assertEqual((await self.asgi(path, payload, auth))[0], 503)
        self.assertEqual(opened, 4)

    async def test_pg_http_health_and_request_logs_are_safe(self):
        from contextlib import asynccontextmanager

        import fastapi_search
        import platform_pg_api

        apps = (
            platform_pg_api.create_app(self.sessions),
            fastapi_search.create_app(self.root, 18765, pg_sessions=self.sessions,
                                      source_root=self.root),
        )
        logger = 'uvicorn.error.trading.requests'
        for app in apps:
            self.app = app
            headers = {}
            with self.assertLogs(logger, 'INFO') as request_log:
                self.assertEqual(await self.asgi('/health/live?token=private-query', {},
                                                 {'x-request-id': 'private-id', 'authorization': 'private-key'},
                                                 method='GET', response_headers=headers), (200, {'status': 'ok'}))
            event = json.loads(request_log.records[0].getMessage())
            self.assertEqual(event['request_id'], headers['x-request-id'])
            self.assertRegex(event['request_id'], r'^[0-9a-f]{32}$')
            self.assertEqual((event['route'], event['method'], event['status']), ('/health/live', 'GET', 200))
            self.assertGreaterEqual(event['duration_ms'], 0)
            self.assertNotIn('private-', request_log.records[0].getMessage())
            self.assertEqual(await self.asgi('/health/ready', {}, {}, method='GET'), (200, {'status': 'ok'}))

        # Captures the template of a route with a secret path segment, never the actual URL.
        with self.assertLogs(logger, 'INFO') as file_log:
            await self.asgi('/public/documents/private-token?metadata=private-query', {},
                            {'cookie': 'private-cookie'}, method='GET')
            await self.asgi('/private-missing', {'data': 'private-body'}, {}, method='POST')
        self.assertEqual([json.loads(record.getMessage())['route'] for record in file_log.records],
                         ['/public/documents/{rest:path}', '<unmatched>'])
        for record in file_log.records:
            self.assertNotIn('private-', record.getMessage())

        async with self.engine.begin() as connection:
            await connection.execute(text('UPDATE platform_schema_version SET version=999'))
        for app in apps:
            self.app = app
            self.assertEqual(await self.asgi('/health/ready', {}, {}, method='GET'),
                             (503, {'status': 'unavailable'}))
            self.assertEqual(await self.asgi('/health/live', {}, {}, method='GET'),
                             (200, {'status': 'ok'}))

        @asynccontextmanager
        async def offline():
            raise OSError('private host and connection parameters')
            yield

        self.app = platform_pg_api.create_app(offline)
        self.assertEqual(await self.asgi('/health/ready', {}, {}, method='GET'),
                         (503, {'status': 'unavailable'}))
        self.assertEqual(await self.asgi('/health/live', {}, {}, method='GET'), (200, {'status': 'ok'}))

    async def test_pg_upload_decodes_before_card_lock_and_preserves_error_order(self):
        import threading

        day, browser, _ = await self._configure_card_edit()
        status, found = await self.asgi('/api/search?date=' + day, {}, browser, method='GET')
        self.assertEqual(status, 200, found)
        version = found['results'][0]['version']
        started, resume = threading.Event(), threading.Event()
        decode = web_core.decode_document_upload

        def pause(files):
            started.set()
            if not resume.wait(10):
                raise AssertionError('File decoder was not released')
            return decode(files)

        with patch.object(web_core, 'decode_document_upload', pause):
            upload = asyncio.create_task(self.asgi('/api/terms/1/documents', {
                'date': day, 'version': version, 'files': [{'name': 'invalid.pdf', 'data': '?'}],
            }, browser))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 3))
                async with asyncio.timeout(4):
                    result = await self.asgi('/api/terms/1/offer-type', {
                        'date': day, 'version': version, 'offer_type': 'invoice',
                    }, browser)
                self.assertEqual(result[0], 200, result)
            finally:
                resume.set()
                outcome = await upload
            self.assertEqual(outcome, (409, {
                'error': 'Данные изменились или предложение снято; обновите список',
            }))
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(text('SELECT COUNT(*) FROM documents')), 0)

    async def test_pg_import_rechecks_verified_identity_after_company_edit_commits(self):
        await self._verify_import_after_company_identity_edit(commit=True)

    async def test_pg_import_reuses_verified_identity_after_company_edit_rolls_back(self):
        await self._verify_import_after_company_identity_edit(commit=False)

    async def _verify_import_after_company_identity_edit(self, *, commit):
        import platform_pg_updates

        await self._configure_import_fixture()
        inn = '7707083893'
        await self._seed_offer_projection_rows((
            ("UPDATE companies SET inn=:inn,inn_status='verified' WHERE id=1", {'inn': inn}),
        ))
        auth = {'Authorization': 'Bearer ' + KEY}
        version = await self.compare('/agent/v1/query', {
            'command': 'entity-version', 'payload': {'entity': 'company', 'id': 1},
        }, auth, 200)
        edit = {'command': 'update', 'payload': {
            'action': 'company_identity', 'company_id': 1, 'inn': None, 'inn_status': 'missing',
            'reason': 'Company identity changed', 'expected_version': version['version'],
        }}
        incoming = {'command': 'import', 'payload': {'message_id': 1, 'offers': [{
            'company': {'name': 'Verified company from source', 'inn': inn, 'inn_status': 'verified',
                        'confirmation_kind': 'user', 'confirmation_source': 'Synthetic document'},
            'terms': [{'category': 'Import fixture'}],
        }]}}
        edit_key, import_key = 'audit-identity-edit', 'audit-identity-import'
        pg_auth = {key.lower(): value for key, value in auth.items()}
        path = '/agent/v1/execute'
        wrote_identity = asyncio.Event()
        release = asyncio.Event()
        apply_identity = platform_pg_updates._company_identity

        async def hold_edit(*args, **kwargs):
            result = await apply_identity(*args, **kwargs)
            wrote_identity.set()
            await release.wait()
            if not commit:
                raise RuntimeError('Simulated failure after identity and audit writes')
            return result

        with patch.object(platform_pg_updates, '_company_identity', side_effect=hold_edit):
            editor = asyncio.create_task(self.asgi(path, edit, {**pg_auth, 'idempotency-key': edit_key}))
            importer = None
            try:
                await asyncio.wait_for(wrote_identity.wait(), 5)
                importer = asyncio.create_task(self.asgi(path, incoming, {**pg_auth, 'idempotency-key': import_key}))
                await asyncio.wait_for(self._wait_import_lock('%companies%'), 5)
            finally:
                release.set()
                results = await asyncio.wait_for(asyncio.gather(
                    *(task for task in (editor, importer) if task is not None),
                ), 5)

        edited, imported = results
        self.assertEqual([edited[0], imported[0]], [200 if commit else 500, 200], results)
        self.assertEqual(await self.asgi(path, incoming, {**pg_auth, 'idempotency-key': import_key}), imported)
        if commit:
            self.assertEqual(self.legacy(path, edit, {**auth, 'Idempotency-Key': edit_key}), edited)
        legacy_status, legacy_imported = self.legacy(path, incoming, {**auth, 'Idempotency-Key': import_key})
        self.assertEqual(legacy_status, 200, legacy_imported)
        self.assertEqual(imported[1]['term_ids'], legacy_imported['term_ids'])
        company_id, = imported[1]['company_ids']
        self.assertEqual(company_id == 1, not commit)

        queries = (
            'SELECT name,inn,inn_status FROM companies ORDER BY id',
            'SELECT c.name,c.inn,c.inn_status FROM offers o JOIN companies c ON c.id=o.company_id ORDER BY o.id',
            'SELECT action FROM history ORDER BY id',
            'SELECT key FROM operations ORDER BY key',
        )
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as legacy:
            expected = [legacy.execute(query).fetchall() for query in queries]
        async with self.engine.connect() as conn:
            actual = [[tuple(row) for row in (await conn.execute(text(query))).all()] for query in queries]
        self.assertEqual(actual, expected)

    async def test_wa_mapping_preview_http_is_explicit_and_byte_exact(self):
        import platform_pg_agent_operations as operations
        import platform_pg_api
        import platform_pg_wa_migration_draft as draft

        chat = await operations.execute(self.sessions, 'chat', {'name': 'Synthetic WA', 'platform': 'whatsapp'}, 'syntheticwa00001')
        async with self.engine.begin() as db:
            await draft.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
            instance = str(await db.scalar(text('SELECT instance_ref FROM platform_instance')))
        key = str(uuid4())
        source = {'platform': 'whatsapp', 'archive_namespace': str(uuid4()), 'session_id': 's', 'source_chat_id': 'g'}
        data = {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': key, 'source': source,
                'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'test'}
        request = {'command': 'wa-source-mapping-set-v2', 'payload': data}
        auth = {'Authorization': 'Bearer ' + KEY}
        with patch.dict(os.environ, {'TRADING_WA_EXPERIMENTAL': '1'}):
            from fastapi import FastAPI
            self.app = FastAPI()
            platform_pg_api.register_agent_routes(self.app, self.sessions, source_root=self.root, _synthetic_wa=True)
            status, first = await self.asgi('/agent/v1/execute', request, {**auth, 'Idempotency-Key': key})
            self.assertEqual(status, 200, first)
            self.assertEqual(await self.asgi('/agent/v1/execute', request, {**auth, 'Idempotency-Key': key}), (200, first))
            status, conflict = await self.asgi('/agent/v1/execute', {**request, 'payload': {**data, 'reason': 'changed'}},
                                                {**auth, 'Idempotency-Key': key})
            self.assertEqual((status, conflict['error']['code']), (409, 'idempotency_conflict'))
            status, lookup = await self.asgi('/agent/v1/query', {'command': 'wa-source-operation-get-v2',
                'payload': {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': key}}, auth)
            self.assertEqual(status, 200, lookup)
            self.assertEqual(lookup['payload']['result']['result'], first['payload']['result'])
            status, readback = await self.asgi('/agent/v1/query', {'command': 'wa-source-mapping-get-v2',
                'payload': {'schema_version': 2, 'instance_ref': instance, 'source': source}}, auth)
            self.assertEqual(status, 200, readback)
            self.assertEqual(readback['payload']['result'], first['payload']['result'])
            import platform_pg_wa_events as events
            fixtures = json.loads((Path(__file__).resolve().parent.parent / 'Проект-WhatsApp-контракта' / 'fixtures.json').read_text())
            event = copy.deepcopy(next(item['value'] for item in fixtures if item['valid'] and item['definition'] == 'request_wa-source-event-register-v2'))
            event_key = str(uuid4())
            event['payload'].update(instance_ref=instance, idempotency_key=event_key, mapping={'chat_id': chat['chat_id'], 'revision': '1'})
            event['payload']['observation'].update(source)
            event['payload']['event']['raw_event']['session'] = source['session_id']
            event['payload']['event']['raw_event']['payload']['from'] = source['source_chat_id']
            import hashlib
            file_data = b'http synthetic file'
            file_version, file_id = str(uuid4()), str(uuid4())
            manifest = {'file_id': file_id, 'version_id': file_version, 'filename': 'fixture.pdf',
                        'mime_type': 'application/pdf', 'size': len(file_data), 'sha256': hashlib.sha256(file_data).hexdigest()}
            event['payload']['event']['attachments'] = [manifest]
            event['payload']['event']['raw_event']['payload'].update(hasMedia=True,
                media={'filename': manifest['filename'], 'mimetype': manifest['mime_type']})
            canonical_input = json.dumps(event, ensure_ascii=True).encode()
            digest = events._event_hash(canonical_input)
            event['payload']['event']['event_key'] = event['payload']['event']['raw_sha256'] = digest
            status, registered = await self.asgi('/agent/v1/execute', event, {**auth, 'Idempotency-Key': event_key})
            self.assertEqual(status, 200, registered)
            status, event_read = await self.asgi('/agent/v1/query', {'command': 'wa-source-event-get-v2',
                'payload': {'schema_version': 2, 'instance_ref': instance, 'event_id': registered['payload']['result']['event_id']}}, auth)
            self.assertEqual(status, 200, event_read)
            self.assertEqual(event_read['payload']['result']['event'], event['payload']['event'])
            stage_key = str(uuid4())
            stage = {'command': 'wa-source-file-stage-v2', 'payload': {'schema_version': 2, 'instance_ref': instance,
                'idempotency_key': stage_key, 'event_id': registered['payload']['result']['event_id'], 'attachment': manifest,
                'data_base64': base64.b64encode(file_data).decode(), 'expected_observation_state_revision': '1',
                'expected_attachment_revision': '1'}}
            status, staged = await self.asgi('/agent/v1/execute', stage, {**auth, 'Idempotency-Key': stage_key})
            self.assertEqual(status, 200, staged)
            publish_key = str(uuid4())
            publish = {'command': 'wa-source-file-publish-v2', 'payload': {'schema_version': 2, 'instance_ref': instance,
                'idempotency_key': publish_key, 'event_id': registered['payload']['result']['event_id'], 'version_id': file_version,
                'blob_id': staged['payload']['result']['blob_id'], 'expected_sha256': manifest['sha256'],
                'expected_observation_state_revision': '2', 'expected_attachment_revision': '2'}}
            status, published = await self.asgi('/agent/v1/execute', publish, {**auth, 'Idempotency-Key': publish_key})
            self.assertEqual(status, 200, published)
            status, read = await self.asgi('/agent/v1/query', {'command': 'wa-source-file-read-v2', 'payload': {
                'schema_version': 2, 'instance_ref': instance, 'event_id': registered['payload']['result']['event_id'],
                'version_id': file_version, 'blob_id': staged['payload']['result']['blob_id']}}, auth)
            self.assertEqual(status, 200, read)
            self.assertEqual(base64.b64decode(read['payload']['result']['data_base64']), file_data)

    async def test_wa_preview_refuses_writes_on_v19(self):
        import platform_pg_api
        key = str(uuid4())
        async with self.sessions() as db:
            instance = str(await db.scalar(text('SELECT instance_ref FROM platform_instance')))
        payload = {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': key,
            'source': {'platform': 'whatsapp', 'archive_namespace': str(uuid4()), 'session_id': 's', 'source_chat_id': 'g'},
            'chat_id': 1, 'expected_revision': None, 'reason': 'test'}
        with patch.dict(os.environ, {'TRADING_WA_EXPERIMENTAL': '1'}):
            self.app = platform_pg_api.create_app(self.sessions, source_root=self.root)
            status, _ = await self.asgi('/agent/v1/execute', {'command': 'wa-source-mapping-set-v2', 'payload': payload},
                {'Authorization': 'Bearer ' + KEY, 'Idempotency-Key': key})
            self.assertEqual(status, 422)
            from fastapi import FastAPI
            self.app = FastAPI()
            platform_pg_api.register_agent_routes(self.app, self.sessions, source_root=self.root, _synthetic_wa=True)
            status, result = await self.asgi('/agent/v1/execute', {'command': 'wa-source-mapping-set-v2', 'payload': payload},
                {'Authorization': 'Bearer ' + KEY, 'Idempotency-Key': key})
        self.assertEqual((status, result['error']['code']), (400, 'capability_missing'))
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT version FROM platform_schema_version')), self.migration.VERSION)
            self.assertIsNone(await db.scalar(text("SELECT to_regclass('s1_wa_mapping')")))

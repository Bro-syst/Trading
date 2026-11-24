"""Stage-one tests use a named throwaway PostgreSQL database and fake getMe."""
import asyncio
import json
import os
import unittest
from uuid import uuid4
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import fastapi_pg_telegram as http
import platform_pg_migrate
import platform_pg_telegram as tg

URL = os.environ.get('TELEGRAM_STAGE1_TEST_DATABASE_URL', '')


class ParsingTests(unittest.TestCase):
    def test_validation(self):
        self.assertTrue(http._valid({'action': 'connect', 'token': '123:abc-X', 'expected_revision': 'r'}, 'bot'))
        for payload in ({'action': 'connect', 'token': 'a', 'expected_revision': 'r', 'extra': 1},
                        {'action': 'connect', 'token': 'a/b', 'expected_revision': 'r'},
                        {'action': 'disconnect', 'expected_revision': ''},
                        {'action': 'disconnect', 'expected_revision': '\ud800'}):
            self.assertFalse(http._valid(payload, 'bot'))
        with self.assertRaises(ValueError):
            json.loads('{"x":1,"x":2}', object_pairs_hook=http._pairs)
        self.assertTrue(http._uuid(str(uuid4())))
        self.assertFalse(http._uuid('bad'))

    def test_offline_cli_requires_explicit_stopped_owner_attestation(self):
        from contextlib import redirect_stdout
        from io import StringIO
        output = StringIO()
        key = str(uuid4())
        with patch.object(tg, '_provision', new_callable=AsyncMock) as provision, \
             patch.object(tg, '_recover', new_callable=AsyncMock) as recover, redirect_stdout(output):
            tg.main(['provision'])
            provision.assert_awaited_once()
            tg.main(['authorize-recovery', '--command-key', key, '--all-api-processes-stopped'])
            recover.assert_awaited_once_with(key)
            with self.assertRaises(SystemExit):
                tg.main(['authorize-recovery', '--command-key', key])
            self.assertEqual(recover.await_count, 1)
            recover.side_effect = RuntimeError('private token and filesystem path')
            with self.assertRaises(SystemExit):
                tg.main(['authorize-recovery', '--command-key', key, '--all-api-processes-stopped'])
        self.assertNotIn('private token', output.getvalue())


@unittest.skipUnless(URL.endswith('/telegram_stage1_synthetic_20261123'), 'requires explicitly named isolated test database')
class PostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine(URL, hide_parameters=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as c:
            await c.execute(text('DROP SCHEMA IF EXISTS telegram_test CASCADE'))
            await c.execute(text('CREATE SCHEMA telegram_test'))
        await self.engine.dispose()
        self.engine = create_async_engine(URL, hide_parameters=True, connect_args={'server_settings': {'search_path': 'telegram_test'}})
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        await platform_pg_migrate.migrate(self.engine)
        self.key = b'x' * 32
        await tg.initialize_verifier(self.sessions, self.key)
        self.calls = []
        async def fake(token):
            self.calls.append(token)
            if token == 'bad':
                raise tg.TelegramError(422, 'invalid_bot_token')
            if token == 'offline':
                raise tg.TelegramError(503, 'telegram_unavailable')
            return {'bot_id': '42', 'username': 'fake_bot', 'display_name': 'Fake'}
        self.fake = fake

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def call(self, key, payload, route='bot', secret=None, reveal=False, fake=None):
        return await tg.command(self.sessions, secret or self.key, key, route, payload, fake or self.fake, reveal_allowed=reveal)

    async def test_success_replay_cas_errors_and_key_verifier(self):
        initial = await tg.status(self.sessions, False)
        self.assertEqual(initial['quarantine']['receiving']['state'], 'unknown')
        r = initial['bot_settings_revision']
        payload = {'action': 'connect', 'token': 'fake:one', 'expected_revision': r}
        key = str(uuid4())
        code, connected = await self.call(key, payload)
        self.assertEqual(code, 200)
        self.assertEqual(connected['bot']['bot_id'], '42')
        self.assertNotIn('fake:one', json.dumps(connected))
        self.assertEqual(await self.call(key, payload), (code, connected))
        self.assertEqual(self.calls, ['fake:one'])
        with self.assertRaises(tg.TelegramError) as raised:
            await self.call(key, {**payload, 'token': 'fake:two'})
        self.assertEqual(raised.exception.code, 'idempotency_conflict')
        for token, code, error in [('bad', 422, 'invalid_bot_token'), ('offline', 503, 'telegram_unavailable')]:
            p = {**payload, 'token': token}
            k = str(uuid4())
            self.assertEqual(await self.call(k, p), (code, {'code': error}))
            self.assertEqual(await self.call(k, p), (code, {'code': error}))
            self.assertEqual(self.calls.count(token), 1)
        stale = {'action': 'disconnect', 'expected_revision': r}
        stale_key = str(uuid4())
        self.assertEqual(await self.call(stale_key, stale), (409, {'code': 'revision_conflict'}))
        self.assertEqual(await self.call(stale_key, stale), (409, {'code': 'revision_conflict'}))
        with self.assertRaises(tg.TelegramError) as raised:
            await self.call(key, payload, secret=b'z' * 32)
        self.assertEqual(raised.exception.code, 'storage_unavailable')
        self.assertEqual((await tg.status(self.sessions, False))['bot'], connected['bot'])
        async with self.sessions() as session:
            commands = (await session.execute(text('SELECT body_mac, result::text FROM telegram_commands'))).all()
            self.assertNotIn('fake:one', repr(commands))

    async def test_concurrent_late_cas_and_reveal(self):
        original = (await tg.status(self.sessions, True))['bot_settings_revision']
        entered, release = asyncio.Event(), asyncio.Event()
        async def slow(token):
            self.calls.append(token)
            entered.set()
            await release.wait()
            return {'bot_id': '42', 'username': None, 'display_name': 'Fake'}
        p = {'action': 'connect', 'token': 'fake:slow', 'expected_revision': original}
        k = str(uuid4())
        pending = asyncio.create_task(self.call(k, p, fake=slow))
        await entered.wait()
        with self.assertRaises(tg.TelegramError) as raised:
            await self.call(k, p, fake=slow)
        self.assertEqual(raised.exception.code, 'operation_blocked')
        different = {**p, 'token': 'fake:other'}
        with self.assertRaises(tg.TelegramError) as raised:
            await self.call(k, different, fake=slow)
        self.assertEqual(raised.exception.code, 'idempotency_conflict')
        disconnect = {'action': 'disconnect', 'expected_revision': original}
        self.assertEqual((await self.call(str(uuid4()), disconnect))[0], 200)
        release.set()
        self.assertEqual(await pending, (409, {'code': 'revision_conflict'}))
        self.assertIsNone((await tg.status(self.sessions, True))['bot'])
        self.assertEqual(self.calls.count('fake:slow'), 1)
        r = (await tg.status(self.sessions, True))['bot_settings_revision']
        _, data = await self.call(str(uuid4()), {'action': 'connect', 'token': 'fake:reveal', 'expected_revision': r})
        reveal = {'expected_revision': data['bot_settings_revision']}
        reveal_key = str(uuid4())
        with self.assertRaises(tg.TelegramError):
            await self.call(reveal_key, reveal, 'reveal')
        self.assertEqual(await self.call(reveal_key, reveal, 'reveal', reveal=True), (200, {'token': 'fake:reveal'}))
        self.assertEqual(await self.call(reveal_key, reveal, 'reveal', reveal=True), (200, {'token': 'fake:reveal'}))
        async with self.sessions() as session:
            result = (await session.execute(text('SELECT result::text FROM telegram_commands WHERE key=CAST(:key AS uuid)'), {'key': reveal_key})).scalar_one()
            self.assertNotIn('fake:reveal', result)

    async def test_reveal_revision_key_checks_and_network_exception(self):
        revision = (await tg.status(self.sessions, False))['bot_settings_revision']
        with self.assertRaises(tg.TelegramError) as raised:
            await self.call(str(uuid4()), {'expected_revision': revision}, 'reveal', reveal=True)
        self.assertEqual(raised.exception.code, 'not_found')
        with self.assertRaises(tg.TelegramError) as raised:
            await self.call(str(uuid4()), {'expected_revision': 'stale'}, 'reveal', reveal=True)
        self.assertEqual(raised.exception.code, 'revision_conflict')
        async def broken(_):
            raise OSError('fake network failure containing fake:token')
        key = str(uuid4())
        payload = {'action': 'connect', 'token': 'fake:token', 'expected_revision': revision}
        self.assertEqual(await self.call(key, payload, fake=broken), (503, {'code': 'telegram_unavailable'}))
        self.assertEqual(await self.call(key, payload), (503, {'code': 'telegram_unavailable'}))
        with self.assertRaises(ValueError):
            await tg.authorize_stopped_owner(self.sessions, self.key, 'not-a-uuid')
        with self.assertRaises(ValueError):
            await tg.authorize_stopped_owner(self.sessions, b'z' * 32, key)
        with self.assertRaises(ValueError):
            await tg.authorize_stopped_owner(self.sessions, self.key, key)

    async def test_verifier_change_fences_inflight(self):
        revision = (await tg.status(self.sessions, False))['bot_settings_revision']
        entered, release = asyncio.Event(), asyncio.Event()
        async def slow(_):
            entered.set()
            await release.wait()
            return {'bot_id': '42', 'username': None, 'display_name': 'Fake'}
        payload = {'action': 'connect', 'token': 'fake:verify', 'expected_revision': revision}
        pending = asyncio.create_task(self.call(str(uuid4()), payload, fake=slow))
        await entered.wait()
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_bot_settings SET verifier='wrong'"))
        release.set()
        with self.assertRaises(tg.TelegramError) as raised:
            await pending
        self.assertEqual(raised.exception.code, 'storage_unavailable')
        self.assertIsNone((await tg.status(self.sessions, False))['bot'])

    async def test_recover_pending_and_no_reinitialization(self):
        revision = (await tg.status(self.sessions, False))['bot_settings_revision']
        payload = {'action': 'connect', 'token': 'fake:crash', 'expected_revision': revision}
        key, old_owner = str(uuid4()), str(uuid4())
        async with self.sessions.begin() as session:
            await session.execute(text("INSERT INTO telegram_commands (key, route, body_mac, owner, generation, status) VALUES (CAST(:key AS uuid), 'bot', :mac, CAST(:owner AS uuid), 1, 'pending')"),
                                  {'key': key, 'mac': tg.body_mac(self.key, 'bot', payload), 'owner': old_owner})
        with self.assertRaises(ValueError):
            await tg.initialize_verifier(self.sessions, self.key)
        with self.assertRaises(tg.TelegramError) as raised:
            await self.call(key, payload)
        self.assertEqual(raised.exception.code, 'operation_blocked')
        await tg.authorize_stopped_owner(self.sessions, self.key, key)
        self.assertEqual((await self.call(key, payload))[0], 200)
        async with self.sessions() as session:
            row = (await session.execute(text('SELECT owner, generation, status FROM telegram_commands WHERE key=CAST(:key AS uuid)'), {'key': key})).mappings().one()
            self.assertEqual(row['generation'], 3)
            self.assertNotEqual(str(row['owner']), old_owner)
            self.assertEqual(row['status'], 'terminal')

    async def test_offline_entrypoints_use_configured_database_and_key(self):
        import platform_database
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE telegram_bot_settings SET verifier=NULL'))
        with patch.object(platform_database, 'database_url', return_value='synthetic'), \
             patch.object(platform_database, 'create_database', return_value=(self.engine, self.sessions)), \
             patch.object(tg, 'load_key', return_value=self.key):
            await tg._provision()
            with self.assertRaises(ValueError):
                await tg._provision()
            initial = await tg.status(self.sessions, False)
            payload = {'action': 'disconnect', 'expected_revision': initial['bot_settings_revision']}
            key = str(uuid4())
            async with self.sessions.begin() as db:
                await db.execute(text("INSERT INTO telegram_commands (key, route, body_mac, owner, generation, status) VALUES (CAST(:key AS uuid), 'bot', :mac, CAST(:owner AS uuid), 1, 'pending')"),
                                 {'key': key, 'owner': str(uuid4()), 'mac': tg.body_mac(self.key, 'bot', payload)})
            await tg._recover(key)
            self.assertEqual((await self.call(key, payload))[0], 200)

    async def test_late_owner_is_fenced_and_live_owner_not_recovered(self):
        revision = (await tg.status(self.sessions, False))['bot_settings_revision']
        payload = {'action': 'connect', 'token': 'fake:late', 'expected_revision': revision}
        key = str(uuid4())
        entered, release = asyncio.Event(), asyncio.Event()
        async def slow(_):
            entered.set()
            await release.wait()
            return {'bot_id': '42', 'username': None, 'display_name': 'Late'}
        pending = asyncio.create_task(self.call(key, payload, fake=slow))
        await entered.wait()
        with self.assertRaisesRegex(ValueError, 'owner still connected'):
            await tg.authorize_stopped_owner(self.sessions, self.key, key)
        # Simulate an already fenced owner, independently of the live lock.
        async with self.sessions.begin() as session:
            await session.execute(text('UPDATE telegram_commands SET generation=generation+1 WHERE key=CAST(:key AS uuid)'), {'key': key})
        release.set()
        with self.assertRaises(tg.TelegramError) as raised:
            await pending
        self.assertEqual(raised.exception.code, 'operation_blocked')
        self.assertIsNone((await tg.status(self.sessions, False))['bot'])

    async def test_http_routes_reject_bad_inputs_and_use_fake(self):
        async def access(request: Request):
            if request.headers.get('x-test-session') != 'ok':
                raise HTTPException(401)
            if request.method == 'POST' and (request.headers.get('origin') != 'http://local.test' or request.headers.get('x-csrf-token') != 'ok'):
                raise HTTPException(403)
            request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(http.pg_telegram(self.sessions, access))
        app.state.telegram_get_me = self.fake
        async def request(method, path, body=b'', headers=None):
            messages = []
            async def receive():
                return {'type': 'http.request', 'body': body, 'more_body': False}
            async def send(message):
                messages.append(message)
            hs = {'host': 'local.test', 'content-type': 'application/json', 'content-length': str(len(body)), **(headers or {})}
            await app({'type': 'http', 'method': method, 'path': path, 'scheme': 'http', 'query_string': b'',
                       'raw_path': path.encode(), 'headers': [(k.encode(), v.encode()) for k, v in hs.items()]}, receive, send)
            return messages[0]['status'], json.loads(messages[-1]['body'])
        prefix = http.PREFIX
        self.assertEqual((await request('GET', prefix + '/status'))[0], 401)
        headers = {'x-test-session': 'ok', 'origin': 'http://local.test', 'x-csrf-token': 'ok', 'idempotency-key': str(uuid4())}
        with patch('platform_pg_telegram.load_key', return_value=self.key):
            status, initial = await request('GET', prefix + '/status', headers=headers)
            self.assertEqual(status, 200)
            payload = {'action': 'connect', 'token': 'fake:http', 'expected_revision': initial['bot_settings_revision']}
            self.assertEqual((await request('POST', prefix + '/bot', json.dumps(payload).encode(), {**headers, 'origin': 'http://evil.test'}))[0], 403)
            self.assertEqual((await request('POST', prefix + '/bot', b'{"action":"connect","action":"disconnect"}', headers))[0], 422)
            self.assertEqual((await request('POST', prefix + '/bot', b'[]', headers))[0], 422)
            self.assertEqual((await request('POST', prefix + '/bot', b'', headers))[0], 422)
            self.assertEqual((await request('POST', prefix + '/bot', b'x' * 1000001, headers))[0], 413)
            self.assertEqual((await request('POST', prefix + '/bot', b'{}', {**headers, 'content-type': 'text/plain'}))[0], 422)
            self.assertEqual((await request('POST', prefix + '/bot', json.dumps(payload).encode(), {**headers, 'idempotency-key': 'bad'}))[0], 422)
            code, result = await request('POST', prefix + '/bot', json.dumps(payload).encode(), headers)
            self.assertEqual(code, 200)
            self.assertEqual(result['bot']['bot_id'], '42')
            self.assertNotIn('fake:http', json.dumps(result))
            code, error = await request('POST', prefix + '/bot', json.dumps({**payload, 'token': 'fake:different'}).encode(), headers)
            self.assertEqual((code, error['code']), (409, 'idempotency_conflict'))
            self.assertNotIn('fake:different', json.dumps(error))
            self.assertTrue(http._uuid(error['request_id']))
            code, _ = await request('POST', prefix + '/bot/reveal', json.dumps({'expected_revision': result['bot_settings_revision']}).encode(), headers)
            self.assertEqual(code, 403)
            entered, release = asyncio.Event(), asyncio.Event()
            async def slow(_):
                entered.set()
                await release.wait()
                return {'bot_id': '43', 'username': None, 'display_name': 'After disconnect'}
            app.state.telegram_get_me = slow
            cancelled_payload = {'action': 'connect', 'token': 'fake:cancelled', 'expected_revision': result['bot_settings_revision']}
            cancelled_key = str(uuid4())
            cancelled = asyncio.create_task(request('POST', prefix + '/bot', json.dumps(cancelled_payload).encode(), {**headers, 'idempotency-key': cancelled_key}))
            await entered.wait()
            cancelled.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await cancelled
            release.set()
            for _ in range(100):
                async with self.sessions() as db:
                    state = await db.scalar(text('SELECT status FROM telegram_commands WHERE key=CAST(:key AS uuid)'), {'key': cancelled_key})
                if state == 'terminal':
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(state, 'terminal')
            self.assertEqual((await tg.status(self.sessions, False))['bot']['bot_id'], '43')
        with patch('platform_pg_telegram.load_key', side_effect=ValueError()):
            code, error = await request('POST', prefix + '/bot', json.dumps(payload).encode(), headers)
            self.assertEqual((code, error['code']), (503, 'storage_unavailable'))

    async def test_integrated_client_guard_with_postgres(self):
        import importlib.util
        if importlib.util.find_spec('app') is None or importlib.util.find_spec('httpx') is None:
            self.skipTest('requires portal backend runtime')
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from dataclasses import replace
        from datetime import UTC, datetime, timedelta
        from httpx import ASGITransport, AsyncClient
        from app.infrastructure.config.settings import get_settings
        from app.infrastructure.security.contours import PortalContour
        from app.modules.client_iam.api.dependencies import get_client_auth_service
        from app.modules.client_iam.application.auth_dto import ClientAuthIdentity, ClientAuthSession
        from app.modules.client_iam.application.auth_service import ClientAuthService
        from fastapi_search import create_app
        settings = get_settings()
        now = datetime.now(UTC)
        identity = ClientAuthIdentity(user_id=uuid4(), client_account_id=uuid4(), email='employee@example.test',
                                      email_normalized='employee@example.test', role_code='client_admin',
                                      user_status='active', account_status='active', failed_login_attempts=0,
                                      locked_until=None, password_hash=None, auth_status='active')
        iam_session = ClientAuthSession(id=uuid4(), subject_id=identity.user_id, refresh_token_hash='x' * 64,
                                        csrf_token_hash='x' * 64, token_version=1, created_at=now,
                                        expires_at=now + timedelta(hours=1), revoked_at=None,
                                        last_seen_at=now, idle_expires_at=now + timedelta(hours=1))
        repository = AsyncMock()
        repository.get_identity_by_user_id.return_value = identity
        repository.get_session.return_value = iam_session
        auth = ClientAuthService(settings=settings, repository=repository, unit_of_work=AsyncMock(), audit_writer=AsyncMock())
        token = auth.access_tokens.issue(contour=PortalContour.CLIENT_PANEL, subject_id=identity.user_id, session_id=iam_session.id)
        admin_token = auth.access_tokens.issue(contour=PortalContour.ADMIN_PANEL, subject_id=identity.user_id, session_id=iam_session.id)
        with TemporaryDirectory() as directory, patch('platform_pg_telegram.load_key', return_value=self.key):
            application = create_app(Path(directory), 18814, pg_sessions=self.sessions,
                                     source_root=Path(directory), portal_auth=True)
            application.dependency_overrides[get_client_auth_service] = lambda: auth
            application.state.telegram_get_me = self.fake
            async with AsyncClient(transport=ASGITransport(app=application), base_url='http://127.0.0.1:18814') as client:
                endpoint = http.PREFIX
                denied = await client.get(endpoint + '/status', headers={'Authorization': 'Bearer fake-agent', 'Cookie': 'admin_session=fake; pg_chat_session=fake'})
                self.assertEqual((denied.status_code, denied.json()['code']), (401, 'client_session_missing'))
                self.assertNotIn('request_id', denied.json())  # Existing IAM envelope, explicitly allowed by API contract.
                self.assertEqual(len(denied.headers['x-request-id']), 32)
                for invalid in ('forged', admin_token):
                    client.cookies.set(settings.client_access_cookie_name, invalid)
                    denied = await client.get(endpoint + '/status')
                    self.assertEqual((denied.status_code, denied.json()['code']), (401, 'client_access_token_invalid'))
                client.cookies.set(settings.client_access_cookie_name, token)
                repository.get_session.return_value = replace(iam_session, revoked_at=now)
                denied = await client.get(endpoint + '/status')
                self.assertEqual((denied.status_code, denied.json()['code']), (401, 'client_session_expired'))
                repository.get_session.return_value = iam_session
                repository.get_identity_by_user_id.return_value = replace(identity, user_status='archived')
                denied = await client.get(endpoint + '/status')
                self.assertEqual((denied.status_code, denied.json()['code']), (403, 'client_user_inactive'))
                repository.get_identity_by_user_id.return_value = identity
                denied = await client.get(endpoint + '/status', headers={'Host': 'localhost'})
                self.assertEqual((denied.status_code, denied.json()['code']), (403, 'invalid_host'))
                status = await client.get(endpoint + '/status')
                self.assertEqual(status.status_code, 200)
                payload = {'action': 'connect', 'token': 'fake:integrated', 'expected_revision': status.json()['bot_settings_revision']}
                key = str(uuid4())
                denied = await client.post(endpoint + '/bot', json=payload, headers={'Idempotency-Key': key})
                self.assertEqual((denied.status_code, denied.json()['code']), (403, 'csrf_failed'))
                client.cookies.set(settings.client_csrf_cookie_name, 'csrf')
                headers = {'Idempotency-Key': key, settings.csrf_header_name: 'csrf', 'Origin': 'https://outside.example'}
                denied = await client.post(endpoint + '/bot', json=payload, headers=headers)
                self.assertEqual((denied.status_code, denied.json()['code']), (403, 'csrf_failed'))
                denied = await client.post(endpoint + '/bot', json=payload, headers={**headers, 'Origin': settings.client_panel_frontend_origin, settings.csrf_header_name: 'wrong'})
                self.assertEqual((denied.status_code, denied.json()['code']), (403, 'csrf_failed'))
                self.assertEqual(self.calls, [])
                async with self.sessions() as db:
                    self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_commands')), 0)
                headers['Origin'] = settings.client_panel_frontend_origin
                response = await client.post(endpoint + '/bot', json=payload, headers=headers)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['bot']['bot_id'], '42')
                self.assertNotIn('fake:integrated', response.text)
                self.assertEqual(self.calls, ['fake:integrated'])
                repository.get_session.return_value = replace(iam_session, revoked_at=now)
                denied = await client.post(endpoint + '/bot', json=payload, headers=headers)
                self.assertEqual((denied.status_code, denied.json()['code']), (401, 'client_session_expired'))
                self.assertEqual(self.calls, ['fake:integrated'])

class FakeBotAPITests(unittest.IsolatedAsyncioTestCase):
    async def test_local_fake_http_and_safe_errors(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        class Fake(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                if self.path == '/botinvalid/getMe':
                    self.send_response(401)
                    body = b'{}'
                elif self.path == '/botmalformed/getMe':
                    self.send_response(200)
                    body = b'{"ok":true,"result":{"id":0}}'
                elif self.path == '/botoffline/getMe':
                    self.send_response(500)
                    body = b'{}'
                elif self.path == '/botbadjson/getMe':
                    self.send_response(200)
                    body = b'{broken'
                elif self.path == '/botlarge/getMe':
                    self.send_response(200)
                    body = b' ' * 65537
                else:
                    self.send_response(200)
                    body = b'{"ok":true,"result":{"id":42,"is_bot":true,"first_name":"Fake","username":"fake_bot"}}'
                self.end_headers()
                self.wfile.write(body)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        env = {'TRADING_TELEGRAM_CLOSED_TEST': '1', 'TRADING_TELEGRAM_FAKE_API_BASE': f'http://127.0.0.1:{server.server_port}'}
        with patch.dict(os.environ, env):
            self.assertEqual((await tg.get_me('test'))['bot_id'], '42')
            for token, code in [('invalid', 'invalid_bot_token'), ('malformed', 'telegram_unavailable'),
                                ('offline', 'telegram_unavailable'), ('badjson', 'telegram_unavailable'),
                                ('large', 'telegram_unavailable')]:
                with self.assertRaises(tg.TelegramError) as raised:
                    await tg.get_me(token)
                self.assertEqual(raised.exception.code, code)
        with patch.dict(os.environ, {'TRADING_TELEGRAM_CLOSED_TEST': '0', 'TRADING_TELEGRAM_FAKE_API_BASE': 'http://example.com:1'}):
            with self.assertRaises(tg.TelegramError):
                await tg.get_me('test')

    async def test_key_file_permissions(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            key = Path(directory) / 'key'
            key.write_bytes(b'k' * 32)
            with patch.dict(os.environ, {'TRADING_TELEGRAM_HMAC_KEY_FILE': str(key)}):
                key.chmod(0o644)
                with self.assertRaises(ValueError):
                    tg.load_key()
                key.chmod(0o600)
                self.assertEqual(tg.load_key(), b'k' * 32)
                key.write_bytes(b'short')
                with self.assertRaises(ValueError):
                    tg.load_key()
            with patch.dict(os.environ, {'TRADING_TELEGRAM_HMAC_KEY_FILE': 'relative'}):
                with self.assertRaises(ValueError):
                    tg.load_key()
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ValueError):
                    tg.load_key()

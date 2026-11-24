"""Stage-four route presets on disposable PostgreSQL schemas."""
import asyncio
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text

import platform_pg_chats as chats
import platform_pg_telegram as telegram
import platform_pg_telegram_roles as roles
import platform_pg_telegram_routes as routes
import test_telegram_stage3_roles as previous


@unittest.skipUnless(previous.URL.endswith('/telegram_stage1_synthetic_20261123'), 'requires explicitly named isolated database')
class StageFour(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = previous.StageThree.asyncSetUp
    asyncTearDown = previous.StageThree.asyncTearDown

    async def test_invalid_or_non_source_ids_do_not_create_routes(self):
        await telegram.initialize_verifier(self.sessions, b'k' * 32)
        for source, code in ((0, 'invalid_request'), (3, 'not_found'), (999, 'not_found')):
            with self.assertRaises(telegram.TelegramError) as error:
                await routes.get_route(self.sessions, source)
            self.assertEqual(error.exception.code, code)
        current = await routes.get_route(self.sessions, 1)
        self.assertEqual(await self.command(1, {'recipient_ids': [999], 'expected_revision': current['revision']}),
                         (422, {'code': 'invalid_request'}))
        self.assertEqual(await routes.get_route(self.sessions, 1), current)
        self.assertTrue(routes.valid_route({'recipient_ids': list(range(1, 1001)), 'expected_revision': 'r'}))
        self.assertFalse(routes.valid_route({'recipient_ids': list(range(1, 1002)), 'expected_revision': 'r'}))

    async def command(self, source, payload, key=None):
        async def action(db):
            return await routes.update_route(db, source, payload, 'employee')
        return await roles.execute(self.sessions, b'k' * 32, key or str(uuid4()), f'PUT:routes:{source}', payload, action)

    async def test_persistence_cas_replay_and_role_changes(self):
        await telegram.initialize_verifier(self.sessions, b'k' * 32)
        initial = await routes.get_route(self.sessions, 1)
        self.assertEqual(initial['recipient_ids'], [])
        payload = {'recipient_ids': [2], 'expected_revision': initial['revision']}
        key = str(uuid4())
        status, saved = await self.command(1, payload, key)
        self.assertEqual(status, 200)
        self.assertEqual(saved['recipient_ids'], [2])
        self.assertNotEqual(initial['revision'], saved['revision'])
        self.assertEqual(await self.command(1, payload, key), (status, saved))
        with self.assertRaises(telegram.TelegramError) as error:
            await self.command(1, {**payload, 'recipient_ids': []}, key)
        self.assertEqual(error.exception.code, 'idempotency_conflict')
        self.assertEqual(await self.command(1, payload), (409, {'code': 'revision_conflict'}))
        await self.engine.dispose()
        self.assertEqual(await routes.get_route(self.sessions, 1), saved)
        async with self.sessions.begin() as db:
            await chats.set_recipient(db, {'chat_id': 2, 'enabled': False})
        self.assertEqual(await routes.get_route(self.sessions, 1), saved)
        status, kept = await self.command(1, {'recipient_ids': [2], 'expected_revision': saved['revision']})
        self.assertEqual((status, kept['recipient_ids']), (200, [2]))
        status, cleared = await self.command(1, {'recipient_ids': [], 'expected_revision': kept['revision']})
        self.assertEqual((status, cleared['recipient_ids']), (200, []))
        self.assertEqual(await self.command(1, {'recipient_ids': [2], 'expected_revision': cleared['revision']}),
                         (422, {'code': 'invalid_request'}))
        self.assertEqual(await routes.get_route(self.sessions, 1), cleared)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_bindings')), 0)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM telegram_role_history WHERE action='route'")), 3)

    async def test_concurrent_same_revision_has_one_winner(self):
        await telegram.initialize_verifier(self.sessions, b'k' * 32)
        initial = await routes.get_route(self.sessions, 1)
        first_payload = {'recipient_ids': [2], 'expected_revision': initial['revision']}
        second_payload = {'recipient_ids': [], 'expected_revision': initial['revision']}
        entered, release = asyncio.Event(), asyncio.Event()
        async def held(db):
            result = await routes.update_route(db, 1, first_payload, 'employee')
            entered.set()
            await release.wait()
            return result
        first = asyncio.create_task(roles.execute(self.sessions, b'k' * 32, str(uuid4()), 'PUT:routes:1', first_payload, held))
        await entered.wait()
        second = asyncio.create_task(self.command(1, second_payload))
        await asyncio.sleep(0.05)
        self.assertFalse(second.done())
        release.set()
        self.assertEqual((await first)[0], 200)
        self.assertEqual(await second, (409, {'code': 'revision_conflict'}))
        self.assertEqual((await routes.get_route(self.sessions, 1))['recipient_ids'], [2])

    async def test_http_validation_and_guards(self):
        from fastapi import FastAPI, HTTPException, Request
        from httpx import ASGITransport, AsyncClient
        import fastapi_pg_telegram as api
        await telegram.initialize_verifier(self.sessions, b'k' * 32)
        async def access(request: Request):
            if request.headers.get('x-employee') != 'yes':
                raise HTTPException(401)
            if request.method == 'PUT' and (request.headers.get('origin') != 'http://local' or request.headers.get('x-csrf-token') != 'ok'):
                raise HTTPException(403)
            request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access))
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            path = api.PREFIX + '/routes/1'
            headers = {'x-employee': 'yes', 'origin': 'http://local', 'x-csrf-token': 'ok', 'idempotency-key': str(uuid4())}
            self.assertEqual((await client.get(path)).status_code, 401)
            self.assertEqual((await client.get(api.PREFIX + '/routes/999', headers=headers)).status_code, 404)
            self.assertEqual((await client.get(api.PREFIX + '/routes/0', headers=headers)).status_code, 422)
            initial = (await client.get(path, headers=headers)).json()
            payload = {'recipient_ids': [2], 'expected_revision': initial['revision']}
            self.assertEqual((await client.put(path, json=payload, headers={**headers, 'origin': 'http://evil'})).status_code, 403)
            self.assertEqual((await client.put(path, json=payload, headers={**headers, 'x-csrf-token': 'bad'})).status_code, 403)
            with patch.object(telegram, 'load_key', return_value=b'k' * 32):
                for bad in ({**payload, 'recipient_ids': [2, 2]}, {**payload, 'recipient_ids': [True]},
                            {**payload, 'recipient_ids': list(range(1, 1002))}, {**payload, 'extra': 1}):
                    self.assertEqual((await client.put(path, json=bad, headers=headers)).status_code, 422)
                result = await client.put(path, json=payload, headers=headers)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()['recipient_ids'], [2])
                self.assertEqual((await client.put(path, json=payload, headers=headers)).json(), result.json())
                conflict = await client.put(path, json=payload, headers={**headers, 'idempotency-key': str(uuid4())})
                self.assertEqual((conflict.status_code, conflict.json()['code']), (409, 'revision_conflict'))

    async def test_upgrade_from_v17_preserves_data_and_creates_stable_empty_route(self):
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        import platform_pg_migrate as migrate
        schema = 'test_stage4_upgrade_' + uuid4().hex
        async with self.admin.begin() as admin:
            await admin.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(previous.URL, hide_parameters=True, connect_args={'server_settings': {'search_path': schema}})
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            with patch.object(migrate, 'VERSION', 17), patch.object(migrate, 'MIGRATIONS', migrate.MIGRATIONS[:17]):
                await migrate.migrate(engine)
            async with sessions.begin() as db:
                await db.execute(text("INSERT INTO chats(id,name,recipient,source,source_basis) VALUES (1,'Source',0,true,'user'),(2,'Recipient',1,false,'none')"))
            await migrate.migrate(engine)
            before = await routes.get_route(sessions, 1)
            await migrate.migrate(engine)
            await engine.dispose()
            self.assertEqual(await routes.get_route(sessions, 1), before)
            self.assertEqual(before['recipient_ids'], [])
            async with sessions() as db:
                values = (await db.execute(text('SELECT id,name,recipient,source,source_basis FROM chats ORDER BY id'))).all()
                self.assertEqual([tuple(value) for value in values], [(1, 'Source', 0, True, 'user'), (2, 'Recipient', 1, False, 'none')])
        finally:
            await engine.dispose()
            async with self.admin.begin() as admin:
                await admin.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    async def test_crossed_routes_do_not_deadlock_foreign_key_checks(self):
        await telegram.initialize_verifier(self.sessions, b'k' * 32)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE chats SET source=true,source_basis='user',recipient=1 WHERE id IN (1,2)"))
        a, b = await routes.get_route(self.sessions, 1), await routes.get_route(self.sessions, 2)
        first = {'recipient_ids': [2], 'expected_revision': a['revision']}
        second = {'recipient_ids': [1], 'expected_revision': b['revision']}
        real_route = routes._route
        both_locked = asyncio.Event()
        count = 0
        async def synchronize(db, source_id, *, lock=False):
            nonlocal count
            value = await real_route(db, source_id, lock=lock)
            if lock:
                count += 1
                if count == 2:
                    both_locked.set()
                await asyncio.wait_for(both_locked.wait(), 3)
            return value
        with patch.object(routes, '_route', side_effect=synchronize):
            results = await asyncio.wait_for(asyncio.gather(self.command(1, first), self.command(2, second)), 5)
        self.assertEqual([result[0] for result in results], [200, 200])
        self.assertEqual((await routes.get_route(self.sessions, 1))['recipient_ids'], [2])
        self.assertEqual((await routes.get_route(self.sessions, 2))['recipient_ids'], [1])

    async def test_bot_replacement_does_not_change_saved_route(self):
        await telegram.initialize_verifier(self.sessions, b'k' * 32)
        initial = await routes.get_route(self.sessions, 1)
        status, saved = await self.command(1, {'recipient_ids': [2], 'expected_revision': initial['revision']})
        self.assertEqual(status, 200)
        async def change(bot_id):
            config = await telegram.status(self.sessions, False)
            body = {'action': 'connect', 'token': 'fake:token', 'expected_revision': config['bot_settings_revision']}
            async def get_me(_token):
                return {'bot_id': bot_id, 'display_name': 'Fake', 'username': None}
            return await telegram.command(self.sessions, b'k' * 32, str(uuid4()), 'bot', body, get_me_fn=get_me)
        self.assertEqual((await change('42'))[0], 200)
        self.assertEqual((await change('99'))[0], 200)
        self.assertEqual(await routes.get_route(self.sessions, 1), saved)

    async def test_source_without_offers_and_unbound_recipient_has_route(self):
        await telegram.initialize_verifier(self.sessions, b'k' * 32)
        old = await roles.get_roles(self.sessions, 3)
        async with self.sessions.begin() as db:
            await roles.update_roles(db, 3, {'source': True, 'source_action': 'set', 'recipient': False,
                'expected_revision': old['revision'], 'reason': 'Новый источник'}, 'employee')
            await chats.set_recipient(db, {'chat_id': 4, 'enabled': True})
        current = await routes.get_route(self.sessions, 3)
        status, saved = await self.command(3, {'recipient_ids': [4, 2], 'expected_revision': current['revision']})
        self.assertEqual((status, saved['recipient_ids']), (200, [2, 4]))
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM offers o JOIN messages m ON m.id=o.message_id WHERE m.chat_id=3')), 0)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_bindings')), 0)

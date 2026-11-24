"""Stage-three migration and roles on disposable PostgreSQL schemas only."""
import os
import unittest
from uuid import uuid4
from unittest.mock import AsyncMock, patch

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import platform_pg_chats as chats
import platform_pg_migrate as migrate
import platform_pg_telegram as telegram
import platform_pg_telegram_roles as roles
from starlette.datastructures import QueryParams

URL = os.environ.get('TELEGRAM_STAGE1_TEST_DATABASE_URL', '')


class StageThreeValidation(unittest.TestCase):
    def test_bind_and_set_roles_require_at_least_one_role(self):
        import platform_pg_telegram_bindings as bindings
        payload = {'action': 'set_roles', 'binding_id': str(uuid4()), 'expected_revision': 'r',
                   'internal_chat_id': 1, 'expected_chat_revision': 'r', 'source': False,
                   'source_action': 'set', 'recipient': False, 'reason': 'Убрать роли'}
        self.assertFalse(bindings.valid_binding(payload))
        self.assertFalse(bindings.valid_binding({**payload, 'action': 'bind'}))
        self.assertFalse(bindings.valid_binding({**payload, 'source': 1}))
        self.assertFalse(bindings.valid_binding({**payload, 'binding_id': 'invalid'}))
        self.assertFalse(bindings.valid_binding({**payload, 'action': 'unknown', 'recipient': True}))
        unbind = {**payload, 'action': 'unbind', 'internal_chat_id': None,
                  'expected_chat_revision': None, 'source_action': 'preserve'}
        self.assertTrue(bindings.valid_binding(unbind))
        self.assertFalse(bindings.valid_binding({**unbind, 'recipient': True}))


@unittest.skipUnless(URL.endswith('/telegram_stage1_synthetic_20261123'), 'requires explicitly named isolated database')
class StageThree(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.schema = 'test_stage3_' + uuid4().hex
        self.admin = create_async_engine(URL, hide_parameters=True)
        async with self.admin.begin() as db:
            await db.execute(text(f'CREATE SCHEMA {self.schema}'))
        self.engine = create_async_engine(URL, hide_parameters=True, connect_args={'server_settings': {'search_path': self.schema}})
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        with patch.object(migrate, 'VERSION', 16), patch.object(migrate, 'MIGRATIONS', migrate.MIGRATIONS[:16]):
            await migrate.migrate(self.engine)
        async with self.sessions.begin() as db:
            for query in (
                "INSERT INTO chats(id,name,recipient) VALUES (1,'Historical',1),(2,'Recipient',1),(3,'Message only',0),(4,'Hidden',0)",
                "INSERT INTO companies(id,name,inn_status) VALUES (1,'Fake','missing')",
                "INSERT INTO messages(id,chat_id,date,version,text,path,sha256,registered_at) VALUES (1,1,'2020-01-01',1,'fake','1','x','2020-01-01'),(2,3,'2020-01-01',1,'fake','2','x','2020-01-01')",
                'INSERT INTO offers(id,company_id,message_id) VALUES (1,1,1)',
                "INSERT INTO terms(id,offer_id,data,active) VALUES (1,1,'{}',0)",
                "INSERT INTO history(entity,entity_id,action,data,at) VALUES ('chat',4,'visibility',json_build_object('hidden',true)::text,'2020-01-01')",
            ):
                await db.execute(text(query))
        await migrate.migrate(self.engine)

    async def asyncTearDown(self):
        await self.engine.dispose()
        async with self.admin.begin() as db:
            await db.execute(text(f'DROP SCHEMA {self.schema} CASCADE'))
        await self.admin.dispose()

    async def test_migration_and_legacy_recipient_revision(self):
        async with self.sessions() as db:
            rows = (await db.execute(text('SELECT id,source,source_basis,recipient,roles_revision FROM chats ORDER BY id'))).mappings().all()
            self.assertEqual([(r['source'], r['source_basis'], r['recipient']) for r in rows],
                             [(True, 'migration_from_offer', 1), (False, 'none', 1), (False, 'none', 0), (False, 'none', 0)])
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM offers')), 1)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM messages')), 2)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM history')), 1)
            before = rows[0]['roles_revision']
        async with self.sessions.begin() as db:
            self.assertEqual(await chats.set_recipient(db, {'chat_id': 1, 'enabled': False}), {'chat_id': 1, 'recipient': False})
        async with self.sessions() as db:
            row = (await db.execute(text('SELECT source,source_basis,roles_revision FROM chats WHERE id=1'))).mappings().one()
            self.assertNotEqual(row['roles_revision'], before)
            self.assertTrue(row['source'])
            self.assertEqual(row['source_basis'], 'migration_from_offer')
        await migrate.migrate(self.engine)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT recipient FROM chats WHERE id=1')), 0)

    async def test_offer_trigger_respects_explicit_user_false(self):
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE chats SET source=FALSE,source_basis='user' WHERE id=3"))
            await db.execute(text('INSERT INTO offers(id,company_id,message_id) VALUES (2,1,2)'))
        async with self.sessions() as db:
            row = (await db.execute(text('SELECT source,source_basis FROM chats WHERE id=3'))).mappings().one()
            self.assertFalse(row['source'])
            self.assertEqual(row['source_basis'], 'user')

    async def test_roles_cas_replay_and_never_restore_user_removed_source(self):
        key = b'k' * 32
        await telegram.initialize_verifier(self.sessions, key)
        old = await roles.get_roles(self.sessions, 3)
        payload = {'source': False, 'source_action': 'set', 'recipient': False,
                   'expected_revision': old['revision'], 'reason': 'Явное решение'}
        command_key = str(uuid4())
        async def action(db):
            return await roles.update_roles(db, 3, payload, 'employee')
        result = await roles.execute(self.sessions, key, command_key, 'PUT:roles:3', payload, action)
        self.assertEqual(result[0], 200)
        self.assertEqual(result[1]['source_basis'], 'user')
        self.assertNotEqual(result[1]['revision'], old['revision'])
        self.assertEqual(await roles.execute(self.sessions, key, command_key, 'PUT:roles:3', payload, action), result)
        with self.assertRaises(telegram.TelegramError) as conflict:
            await roles.execute(self.sessions, key, command_key, 'PUT:roles:3', {**payload, 'reason': 'other'}, action)
        self.assertEqual(conflict.exception.code, 'idempotency_conflict')
        stale_key = str(uuid4())
        self.assertEqual(await roles.execute(self.sessions, key, stale_key, 'PUT:roles:3', payload, action),
                         (409, {'code': 'revision_conflict'}))
        async with self.sessions.begin() as db:
            await db.execute(text('INSERT INTO offers(id,company_id,message_id) VALUES (2,1,2)'))
            await chats.set_recipient(db, {'chat_id': 3, 'enabled': True})
            await chats.set_recipient(db, {'chat_id': 3, 'enabled': False})
        actual = await roles.get_roles(self.sessions, 3)
        self.assertFalse(actual['source'])
        self.assertEqual(actual['source_basis'], 'user')
        self.assertFalse(actual['recipient'])
        self.assertNotEqual(actual['revision'], result[1]['revision'])
        self.assertEqual(await roles.execute(self.sessions, key, stale_key, 'PUT:roles:3', payload, action),
                         (409, {'code': 'revision_conflict'}))

    async def test_observed_source_and_hidden_catalog(self):
        async with self.sessions.begin() as db:
            await db.execute(text('INSERT INTO offers(id,company_id,message_id) VALUES (2,1,2)'))
            await db.execute(text("UPDATE chats SET source=TRUE,source_basis='user' WHERE id=4"))
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM telegram_role_history WHERE chat_id=3 AND action='source' AND data->>'basis'='observed_offer'")), 1)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM history WHERE entity='chat' AND action='source'")), 0)
        observed = await roles.get_roles(self.sessions, 3)
        self.assertTrue(observed['source'])
        self.assertEqual(observed['source_basis'], 'observed_offer')
        default = await roles.sources(self.sessions, QueryParams())
        self.assertEqual([item['internal_chat_id'] for item in default['items']], [1, 3])
        with_hidden = await roles.sources(self.sessions, QueryParams('include_hidden=true&limit=1'))
        self.assertEqual(with_hidden['items'][0]['internal_chat_id'], 4)
        self.assertTrue(with_hidden['items'][0]['hidden'])
        next_page = await roles.sources(self.sessions, QueryParams({'include_hidden': 'true', 'limit': '1', 'cursor': with_hidden['next_cursor']}))
        self.assertEqual(next_page['items'][0]['internal_chat_id'], 1)
        with self.assertRaises(telegram.TelegramError) as invalid:
            await roles.sources(self.sessions, QueryParams('cursor=invalid'))
        self.assertEqual(invalid.exception.code, 'invalid_cursor')

    async def test_confirmed_bind_legacy_race_unbind_rebind_and_archive_loss(self):
        import json
        from pathlib import Path
        import sys
        import tempfile
        from zoneinfo import ZoneInfo
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'telegram-collector'))
        import collector
        import platform_pg_telegram_bindings as bindings
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        store = root / 'archive'
        store.mkdir()
        ns, run = str(uuid4()), str(uuid4())
        identity = {'archive_namespace': ns, 'bot_id': '42', 'run_id': run}
        collector.save_json(store / '_состояние' / 'collector-identity.json', {'archive_namespace': ns, 'bot_id': '42'})
        collector.save_json(store / '_состояние' / 'подтверждённые-запуски' / (run + '.json'),
                            {**identity, 'confirmed_at': '2026-11-23T12:00:00+00:00', 'evidence': 'collector_get_me'})
        writer = collector.Collector(store, ZoneInfo('UTC'), object())
        def event(uid, chat):
            return {'update_id': uid, 'message': {'message_id': uid, 'date': 1790000000,
                    'chat': {'id': chat, 'title': 'Same name', 'type': 'group'}}}
        writer.accept(event(1, -1))
        writer.identity = identity
        writer.accept(event(2, -2))
        registry = root / 'archives'
        registry.write_text(json.dumps({'version': 1, 'archives': [{'archive_namespace': ns, 'root': str(store), 'label': 'fake', 'role': 'active'}]}))
        registry.chmod(0o600)
        hmac_key = b'k' * 32
        await telegram.initialize_verifier(self.sessions, hmac_key)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_bot_settings SET bot_id='42',display_name='Fake',token='fake:token'"))
        async def mutation(key, payload):
            async def action(db):
                candidate = await bindings.candidate_for_bind(db, payload['binding_id']) if payload['action'] == 'bind' else None
                return await bindings.update_binding(db, payload, 'employee', candidate)
            return await roles.execute(self.sessions, hmac_key, key, 'POST:bindings', payload, action)
        with patch.dict(os.environ, {'TRADING_TELEGRAM_ARCHIVE_REGISTRY': str(registry)}):
            page = await bindings.list_bindings(self.sessions, QueryParams())
            self.assertEqual(len(page['items']), 2)
            by_id = {item['telegram_chat_id']: item for item in page['items']}
            self.assertEqual(by_id['-1']['provenance']['identity'], 'unknown')
            self.assertEqual(by_id['-2']['provenance']['identity'], 'confirmed')
            self.assertNotEqual(by_id['-1']['binding_id'], by_id['-2']['binding_id'])
            role = await roles.get_roles(self.sessions, 3)
            def bind(candidate):
                return {'action': 'bind', 'binding_id': candidate['binding_id'], 'expected_revision': candidate['revision'],
                        'internal_chat_id': 3, 'expected_chat_revision': role['revision'], 'source': True,
                        'source_action': 'set', 'recipient': True, 'reason': 'Тестовая привязка'}
            denied = await mutation(str(uuid4()), bind(by_id['-1']))
            self.assertEqual(denied, (409, {'code': 'binding_conflict'}))
            self.assertEqual(await roles.get_roles(self.sessions, 3), role)
            request = bind(by_id['-2'])
            key = str(uuid4())
            code, created = await mutation(key, request)
            self.assertEqual(code, 200)
            self.assertEqual(created['binding']['state'], 'bound')
            self.assertEqual(created['binding']['internal_chat_id'], 3)
            self.assertTrue(created['binding']['source'])
            self.assertTrue(created['binding']['recipient'])
            self.assertEqual(await mutation(key, request), (code, created))
            async with self.sessions.begin() as db:
                await chats.set_recipient(db, {'chat_id': 3, 'enabled': False})
            latest = (await bindings.list_bindings(self.sessions, QueryParams('state=bound')))['items'][0]
            self.assertNotEqual(latest['revision'], created['binding']['revision'])
            self.assertFalse(latest['recipient'])
            stale = {'action': 'set_roles', 'binding_id': request['binding_id'],
                     'expected_revision': created['binding']['revision'], 'internal_chat_id': 3,
                     'expected_chat_revision': role['revision'], 'source': True, 'source_action': 'preserve',
                     'recipient': True, 'reason': 'Старое решение'}
            self.assertEqual(await mutation(str(uuid4()), stale), (409, {'code': 'revision_conflict'}))
            role_after_legacy = await roles.get_roles(self.sessions, 3)
            unbind = {'action': 'unbind', 'binding_id': request['binding_id'], 'expected_revision': latest['revision'],
                      'internal_chat_id': None, 'expected_chat_revision': None, 'source': False, 'source_action': 'preserve',
                      'recipient': False, 'reason': 'Отвязка'}
            code, removed = await mutation(str(uuid4()), unbind)
            self.assertEqual(code, 200)
            self.assertIsNone(removed['binding']['current_link'])
            self.assertEqual(removed['binding']['historical_links'][0]['internal_chat_id'], 3)
            self.assertEqual(await roles.get_roles(self.sessions, 3), role_after_legacy)
            role2 = await roles.get_roles(self.sessions, 2)
            rebind = {**request, 'expected_revision': removed['binding']['revision'], 'internal_chat_id': 2,
                      'expected_chat_revision': role2['revision'], 'source': False, 'source_action': 'preserve'}
            code, rebound = await mutation(str(uuid4()), rebind)
            self.assertEqual(code, 200)
            self.assertEqual(rebound['binding']['internal_chat_id'], 2)
            self.assertEqual(rebound['binding']['historical_links'][0]['internal_chat_id'], 3)
            old_source = await bindings.list_bindings(self.sessions, QueryParams('internal_chat_id=3'))
            self.assertEqual(old_source['items'][0]['internal_chat_id'], 2)
            moved = root / 'unavailable'
            store.rename(moved)
            unavailable = await bindings.list_bindings(self.sessions, QueryParams())
            bound = next(item for item in unavailable['items'] if item['binding_id'] == request['binding_id'])
            self.assertEqual(bound['state'], 'unavailable')
            self.assertEqual(bound['internal_chat_id'], 2)
            self.assertEqual(len(bound['historical_links']), 1)
            self.assertEqual(await mutation(key, request), (200, created))

    async def test_role_and_legacy_recipient_serialize_both_orders(self):
        import asyncio
        key = b'k' * 32
        await telegram.initialize_verifier(self.sessions, key)
        role = await roles.get_roles(self.sessions, 2)
        payload = {'source': True, 'source_action': 'set', 'recipient': True,
                   'expected_revision': role['revision'], 'reason': 'Изменение роли'}
        locked, release = asyncio.Event(), asyncio.Event()
        async def legacy_first():
            async with self.sessions.begin() as db:
                await chats.set_recipient(db, {'chat_id': 2, 'enabled': False})
                locked.set()
                await release.wait()
        async def new_action(db):
            return await roles.update_roles(db, 2, payload, 'employee')
        old_task = asyncio.create_task(legacy_first())
        await locked.wait()
        new_task = asyncio.create_task(roles.execute(self.sessions, key, str(uuid4()), 'PUT:roles:2', payload, new_action))
        await asyncio.sleep(0.05)
        self.assertFalse(new_task.done())
        release.set()
        await old_task
        self.assertEqual(await new_task, (409, {'code': 'revision_conflict'}))
        role = await roles.get_roles(self.sessions, 2)
        self.assertFalse(role['source'])
        self.assertFalse(role['recipient'])
        payload = {**payload, 'expected_revision': role['revision']}
        locked2, release2 = asyncio.Event(), asyncio.Event()
        async def held_action(db):
            result = await roles.update_roles(db, 2, payload, 'employee')
            locked2.set()
            await release2.wait()
            return result
        first = asyncio.create_task(roles.execute(self.sessions, key, str(uuid4()), 'PUT:roles:2', payload, held_action))
        await locked2.wait()
        async def legacy_last():
            async with self.sessions.begin() as db:
                return await chats.set_recipient(db, {'chat_id': 2, 'enabled': False})
        second = asyncio.create_task(legacy_last())
        await asyncio.sleep(0.05)
        self.assertFalse(second.done())
        release2.set()
        self.assertEqual((await first)[0], 200)
        self.assertEqual((await second)['recipient'], False)
        final = await roles.get_roles(self.sessions, 2)
        self.assertTrue(final['source'])
        self.assertEqual(final['source_basis'], 'user')
        self.assertFalse(final['recipient'])

    async def test_agent_recipient_keeps_existing_version_contract_and_bumps_role_revision(self):
        before = await roles.get_roles(self.sessions, 1)
        async with self.sessions.begin() as db:
            agent_version = await chats.entity_version(db, 1)
            result = await chats.apply_agent_change(db, 'recipient', {'chat_id': 1, 'enabled': False, 'expected_version': agent_version})
            self.assertEqual(result, {'chat_id': 1, 'recipient': False})
        after = await roles.get_roles(self.sessions, 1)
        self.assertNotEqual(after['revision'], before['revision'])
        self.assertEqual((after['source'], after['source_basis']), (True, 'migration_from_offer'))

    async def test_competing_binds_same_external_chat_are_atomic(self):
        import asyncio
        import platform_pg_telegram_bindings as bindings
        key = b'k' * 32
        await telegram.initialize_verifier(self.sessions, key)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_bot_settings SET bot_id='42',display_name='Fake',token='fake:token'"))
        role2, role3 = await roles.get_roles(self.sessions, 2), await roles.get_roles(self.sessions, 3)
        def candidate():
            ns = str(uuid4())
            return {'binding_id': str(uuid4()), 'revision': 'candidate-revision', 'state': 'unbound',
                    'lifecycle': 'active', 'bot_id': '42', 'telegram_chat_id': '-55', 'telegram_title': 'Fake',
                    'chat_type': 'group', 'last_seen_at': '2026-11-23T12:00:00+00:00',
                    'provenance': {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
                                   'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}}
        def payload(c, role):
            return {'action': 'bind', 'binding_id': c['binding_id'], 'expected_revision': c['revision'],
                    'internal_chat_id': role['internal_chat_id'], 'expected_chat_revision': role['revision'],
                    'source': True, 'source_action': 'set', 'recipient': True, 'reason': 'Оператор'}
        a, b = candidate(), candidate()
        entered, release = asyncio.Event(), asyncio.Event()
        real_update = roles.update_roles
        async def synchronized(*args, **kwargs):
            result = await real_update(*args, **kwargs)
            entered.set()
            await release.wait()
            return result
        async def execute(c, role):
            data = payload(c, role)
            async def action(db):
                return await bindings.update_binding(db, data, 'employee', c)
            return await roles.execute(self.sessions, key, str(uuid4()), 'POST:bindings', data, action)
        with patch.object(roles, 'update_roles', side_effect=synchronized):
            first = asyncio.create_task(execute(a, role2))
            await entered.wait()
            second = asyncio.create_task(execute(b, role3))
            await asyncio.sleep(0.05)
            self.assertFalse(second.done())
            release.set()
            results = await asyncio.gather(first, second)
        self.assertEqual(sorted(result[0] for result in results), [200, 409])
        self.assertEqual(next(result[1]['code'] for result in results if result[0] == 409), 'binding_conflict')
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_bindings')), 1)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM telegram_role_history WHERE action='roles'")), 1)
        final2, final3 = await roles.get_roles(self.sessions, 2), await roles.get_roles(self.sessions, 3)
        self.assertEqual(sum((final2['source'], final3['source'])), 1)

    async def test_client_http_role_and_binding_validation(self):
        import importlib.util
        if importlib.util.find_spec('httpx') is None:
            self.skipTest('requires httpx')
        from fastapi import FastAPI, HTTPException, Request
        from httpx import ASGITransport, AsyncClient
        import fastapi_pg_telegram as api
        import platform_pg_telegram_bindings as bindings
        key = b'k' * 32
        await telegram.initialize_verifier(self.sessions, key)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_bot_settings SET bot_id='42',display_name='Fake',token='fake:token'"))
        async def access(request: Request):
            if request.headers.get('x-employee') != 'yes':
                raise HTTPException(401)
            if request.method in ('PUT', 'POST') and (request.headers.get('origin') != 'http://local' or request.headers.get('x-csrf-token') != 'ok'):
                raise HTTPException(403)
            request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access))
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            prefix = api.PREFIX
            self.assertEqual((await client.get(prefix + '/sources')).status_code, 401)
            headers = {'x-employee': 'yes', 'origin': 'http://local', 'x-csrf-token': 'ok', 'idempotency-key': str(uuid4())}
            listed = await client.get(prefix + '/sources', headers=headers)
            self.assertEqual(listed.status_code, 200)
            self.assertEqual([item['internal_chat_id'] for item in listed.json()['items']], [1])
            self.assertEqual((await client.get(prefix + '/internal-chats/9007199254740992/roles', headers=headers)).status_code, 422)
            current = (await client.get(prefix + '/internal-chats/3/roles', headers=headers)).json()
            payload = {'source': True, 'source_action': 'set', 'recipient': True,
                       'expected_revision': current['revision'], 'reason': 'Принято оператором'}
            self.assertEqual((await client.put(prefix + '/internal-chats/3/roles', json=payload, headers={**headers, 'origin': 'http://evil'})).status_code, 403)
            with patch.object(telegram, 'load_key', return_value=key):
                self.assertEqual((await client.put(prefix + '/internal-chats/3/roles', json={**payload, 'extra': 1}, headers=headers)).status_code, 422)
                result = await client.put(prefix + '/internal-chats/3/roles', json=payload, headers=headers)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()['source_basis'], 'user')
                self.assertEqual((await client.put(prefix + '/internal-chats/3/roles', json=payload, headers=headers)).json(), result.json())
                conflict = await client.put(prefix + '/internal-chats/3/roles', json={**payload, 'reason': 'Другое решение'}, headers=headers)
                self.assertEqual((conflict.status_code, conflict.json()['code']), (409, 'idempotency_conflict'))
                stale = await client.put(prefix + '/internal-chats/3/roles', json=payload, headers={**headers, 'idempotency-key': str(uuid4())})
                self.assertEqual((stale.status_code, stale.json()['code']), (409, 'revision_conflict'))
                ns, binding_id = str(uuid4()), str(uuid4())
                candidate = {'binding_id': binding_id, 'revision': 'candidate-revision', 'state': 'unbound',
                             'lifecycle': 'active', 'bot_id': '42', 'telegram_chat_id': '-55', 'telegram_title': 'Fake',
                             'chat_type': 'group', 'last_seen_at': None,
                             'provenance': {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
                                            'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}}
                binding = {'action': 'bind', 'binding_id': binding_id, 'expected_revision': 'candidate-revision',
                           'internal_chat_id': 3, 'expected_chat_revision': result.json()['revision'], 'source': True,
                           'source_action': 'preserve', 'recipient': True, 'reason': 'Связать'}
                new_headers = {**headers, 'idempotency-key': str(uuid4())}
                self.assertEqual((await client.post(prefix + '/bindings', json={**binding, 'source': 1}, headers=new_headers)).status_code, 422)
                with patch.object(bindings, 'candidate_for_bind', new_callable=AsyncMock, return_value=candidate):
                    created = await client.post(prefix + '/bindings', json=binding, headers=new_headers)
                    self.assertEqual(created.status_code, 200)
                    self.assertEqual(created.json()['binding']['internal_chat_id'], 3)

    async def test_role_rejections_leave_state_unchanged_and_cursor_is_bound_to_filter(self):
        key = b'k' * 32
        await telegram.initialize_verifier(self.sessions, key)
        before = await roles.get_roles(self.sessions, 2)
        for chat_id, code in ((0, 'invalid_request'), (9999, 'not_found')):
            with self.assertRaises(telegram.TelegramError) as error:
                await roles.get_roles(self.sessions, chat_id)
            self.assertEqual(error.exception.code, code)
        payload = {'source': True, 'source_action': 'preserve', 'recipient': True,
                   'expected_revision': before['revision'], 'reason': 'Проверка'}
        async def action(db):
            return await roles.update_roles(db, 2, payload, 'employee')
        self.assertEqual(await roles.execute(self.sessions, key, str(uuid4()), 'PUT:roles:2', payload, action),
                         (409, {'code': 'revision_conflict'}))
        self.assertEqual(await roles.get_roles(self.sessions, 2), before)
        with self.assertRaises(telegram.TelegramError) as error:
            await roles.execute(self.sessions, b'x' * 32, str(uuid4()), 'PUT:roles:2', payload, action)
        self.assertEqual(error.exception.code, 'storage_unavailable')
        for query in ('unknown=1', 'limit=0', 'limit=101', 'include_hidden=maybe', 'q=x&q=y'):
            with self.assertRaises(telegram.TelegramError) as error:
                await roles.sources(self.sessions, QueryParams(query))
            self.assertEqual(error.exception.code, 'invalid_request')
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE chats SET source=true,source_basis='user' WHERE id=3"))
        first = await roles.sources(self.sessions, QueryParams('limit=1'))
        with self.assertRaises(telegram.TelegramError) as error:
            await roles.sources(self.sessions, QueryParams({'limit': '2', 'cursor': first['next_cursor']}))
        self.assertEqual(error.exception.code, 'invalid_cursor')
        self.assertEqual([x['internal_chat_id'] for x in (await roles.sources(self.sessions, QueryParams('q=message')))['items']], [3])

    async def test_binding_cas_conflicts_and_role_change(self):
        import platform_pg_telegram_bindings as bindings
        key = b'k' * 32
        await telegram.initialize_verifier(self.sessions, key)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_bot_settings SET bot_id='42',display_name='Fake',token='fake:token'"))
        role = await roles.get_roles(self.sessions, 3)
        ns, binding_id = str(uuid4()), str(uuid4())
        candidate = {'binding_id': binding_id, 'revision': 'candidate-revision', 'state': 'unbound',
                     'lifecycle': 'active', 'bot_id': '42', 'telegram_chat_id': '-55', 'telegram_title': 'Fake',
                     'chat_type': 'group', 'last_seen_at': None,
                     'provenance': {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
                                    'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}}
        base = {'action': 'bind', 'binding_id': binding_id, 'expected_revision': candidate['revision'],
                'internal_chat_id': 3, 'expected_chat_revision': role['revision'], 'source': True,
                'source_action': 'set', 'recipient': True, 'reason': 'Тест'}
        async def command(payload, observed=candidate):
            async def action(db):
                return await bindings.update_binding(db, payload, 'employee', observed)
            return await roles.execute(self.sessions, key, str(uuid4()), 'POST:bindings', payload, action)
        self.assertEqual(await command({**base, 'expected_revision': 'stale'}), (409, {'code': 'revision_conflict'}))
        self.assertEqual(await command(base, None), (404, {'code': 'not_found'}))
        self.assertEqual(await command(base, {**candidate, 'bot_id': '99'}), (409, {'code': 'binding_conflict'}))
        status, created = await command(base)
        self.assertEqual(status, 200)
        binding = created['binding']
        role = await roles.get_roles(self.sessions, 3)
        current = {**base, 'expected_revision': binding['revision'], 'expected_chat_revision': role['revision']}
        self.assertEqual(await command(current), (409, {'code': 'binding_conflict'}))
        wrong_role = await roles.get_roles(self.sessions, 2)
        self.assertEqual(await command({**current, 'action': 'set_roles', 'internal_chat_id': 2,
                                        'expected_chat_revision': wrong_role['revision']}), (409, {'code': 'binding_conflict'}))
        self.assertEqual(await command({**current, 'action': 'set_roles', 'expected_revision': 'old'}), (409, {'code': 'revision_conflict'}))
        cleared = {**current, 'action': 'set_roles', 'source': False, 'recipient': True}
        status, result = await command(cleared)
        self.assertEqual(status, 200)
        self.assertFalse(result['binding']['source'])
        self.assertTrue(result['binding']['recipient'])
        self.assertEqual((await roles.get_roles(self.sessions, 3))['source_basis'], 'user')
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_bot_settings SET bot_id='99'"))
        unbind = {**current, 'action': 'unbind', 'internal_chat_id': None, 'expected_chat_revision': None,
                  'expected_revision': result['binding']['revision'], 'source': False, 'source_action': 'preserve', 'recipient': False}
        self.assertEqual(await command(unbind), (409, {'code': 'bot_mismatch'}))

    async def test_bot_replacement_closes_links_without_aba_or_same_bot_loss(self):
        import platform_pg_telegram_bindings as bindings
        key = b'k' * 32
        await telegram.initialize_verifier(self.sessions, key)
        ns, binding_id = str(uuid4()), str(uuid4())
        async def change(identity):
            status = await telegram.status(self.sessions, False)
            payload = {'action': 'connect', 'token': 'fake:token', 'expected_revision': status['bot_settings_revision']}
            async def get_me(_token):
                return {'bot_id': identity, 'username': None, 'display_name': 'Fake'}
            return await telegram.command(self.sessions, key, str(uuid4()), 'bot', payload, get_me_fn=get_me)
        self.assertEqual((await change('42'))[0], 200)
        role = await roles.get_roles(self.sessions, 3)
        candidate = {'binding_id': binding_id, 'revision': 'candidate', 'state': 'unbound', 'lifecycle': 'active',
                     'bot_id': '42', 'telegram_chat_id': '-55', 'telegram_title': 'Fake', 'chat_type': 'group',
                     'last_seen_at': None, 'provenance': {'identity': 'confirmed', 'archive_namespace': ns,
                     'observer_bot_id': '42', 'run_id': str(uuid4()), 'observation_id': str(uuid4()),
                     'confirmed_at': '2026-11-23T12:00:00+00:00'}}
        payload = {'action': 'bind', 'binding_id': binding_id, 'expected_revision': 'candidate',
                   'internal_chat_id': 3, 'expected_chat_revision': role['revision'], 'source': True,
                   'source_action': 'set', 'recipient': True, 'reason': 'Тест'}
        async def bind(db):
            return await bindings.update_binding(db, payload, 'employee', candidate)
        status, result = await roles.execute(self.sessions, key, str(uuid4()), 'POST:bindings', payload, bind)
        self.assertEqual(status, 200)
        initial_revision = result['binding']['revision']
        self.assertEqual((await change('42'))[0], 200)
        async with self.sessions() as db:
            saved = (await db.execute(text('SELECT * FROM telegram_bindings'))).mappings().one()
            self.assertEqual(saved['lifecycle'], 'active')
            self.assertEqual(str(saved['revision']), initial_revision)
        self.assertEqual((await change('99'))[0], 200)
        self.assertEqual((await change('42'))[0], 200)
        async with self.sessions() as db:
            saved = (await db.execute(text('SELECT * FROM telegram_bindings'))).mappings().one()
            link = (await db.execute(text('SELECT * FROM telegram_binding_links'))).mappings().one()
            self.assertEqual(saved['lifecycle'], 'historical')
            self.assertIsNone(saved['internal_chat_id'])
            self.assertNotEqual(str(saved['revision']), initial_revision)
            self.assertIsNotNone(link['unlinked_at'])
            self.assertEqual(link['internal_chat_id'], 3)
        self.assertEqual((await roles.get_roles(self.sessions, 3))['source_basis'], 'user')
        stale = {**payload, 'action': 'set_roles', 'expected_revision': initial_revision,
                 'expected_chat_revision': (await roles.get_roles(self.sessions, 3))['revision']}
        async def update(db):
            return await bindings.update_binding(db, stale, 'employee', None)
        self.assertEqual(await roles.execute(self.sessions, key, str(uuid4()), 'POST:bindings', stale, update),
                         (409, {'code': 'revision_conflict'}))

    async def test_binding_list_filters_pagination_and_archive_failures(self):
        import platform_pg_telegram_bindings as bindings
        ns = str(uuid4())
        def item(n):
            return {'binding_id': str(uuid4()), 'current_link': None, 'historical_links': [], 'lifecycle': 'active',
                    'bot_id': '42', 'telegram_chat_id': str(-n), 'telegram_title': f'Name {n}', 'internal_chat_id': None,
                    'internal_name': None, 'chat_type': 'group', 'recipient': False, 'source': False, 'revision': 'r',
                    'provenance': {'archive_namespace': ns}, 'state': 'unbound', 'send_capability': 'unknown', 'last_seen_at': None}
        records = [item(1), item(2)]
        available = [{'archive_namespace': ns, 'access': 'available'}]
        for query in ('bad=1', 'state=broken', 'limit=0', 'scope=x', 'archive_namespace=broken', 'internal_chat_id=-1', 'q=x&q=y'):
            with self.assertRaises(telegram.TelegramError) as error:
                await bindings.list_bindings(self.sessions, QueryParams(query))
            self.assertEqual(error.exception.code, 'invalid_request')
        with patch.object(bindings.archive, 'registry', return_value=available), patch.object(bindings, '_scan', return_value=(records, set())):
            first = await bindings.list_bindings(self.sessions, QueryParams('limit=1'))
            self.assertEqual(len(first['items']), 1)
            second = await bindings.list_bindings(self.sessions, QueryParams({'limit': '1', 'cursor': first['next_cursor']}))
            self.assertEqual(len(second['items']), 1)
            self.assertNotEqual(first['items'][0]['binding_id'], second['items'][0]['binding_id'])
            with self.assertRaises(telegram.TelegramError) as error:
                await bindings.list_bindings(self.sessions, QueryParams({'limit': '2', 'cursor': first['next_cursor']}))
            self.assertEqual(error.exception.code, 'invalid_cursor')
            self.assertEqual(len((await bindings.list_bindings(self.sessions, QueryParams('q=name%201')))['items']), 1)
            for query in ('state=bound', 'scope=history', 'internal_chat_id=3', f'archive_namespace={uuid4()}'):
                self.assertEqual((await bindings.list_bindings(self.sessions, QueryParams(query)))['items'], [])
            async with self.sessions() as db:
                self.assertIsNone(await bindings.candidate_for_bind(db, str(uuid4())))
        with patch.object(bindings.archive, 'registry', side_effect=OSError('unavailable')):
            with self.assertRaises(telegram.TelegramError) as error:
                await bindings.list_bindings(self.sessions, QueryParams())
            self.assertEqual(error.exception.code, 'archive_unavailable')
            async with self.sessions() as db:
                with self.assertRaises(telegram.TelegramError) as error:
                    await bindings.candidate_for_bind(db, str(uuid4()))
                self.assertEqual(error.exception.code, 'archive_unavailable')
        with patch.object(bindings.archive, 'registry', return_value=[]):
            with self.assertRaises(telegram.TelegramError):
                await bindings.list_bindings(self.sessions, QueryParams())
            async with self.sessions() as db:
                with self.assertRaises(telegram.TelegramError):
                    await bindings.candidate_for_bind(db, str(uuid4()))

    async def test_binding_archive_scan_fails_closed(self):
        import platform_pg_telegram_bindings as bindings
        ns = str(uuid4())
        available = {'archive_namespace': ns, 'access': 'available'}
        self.assertEqual(bindings._scan([{**available, 'access': 'unavailable'}], '42'), ([], {ns}))
        with patch.object(bindings.archive, 'candidates', side_effect=OSError('corrupt')):
            self.assertEqual(bindings._scan([available], '42'), ([], {ns}))

    async def test_bot_switch_and_bind_serialize_in_both_orders(self):
        import asyncio
        import platform_pg_telegram_bindings as bindings
        key = b'k' * 32
        await telegram.initialize_verifier(self.sessions, key)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_bot_settings SET bot_id='42',display_name='Fake',token='fake:token'"))
        ns = str(uuid4())
        candidate = {'binding_id': str(uuid4()), 'revision': 'candidate', 'state': 'unbound', 'lifecycle': 'active',
                     'bot_id': '42', 'telegram_chat_id': '-55', 'telegram_title': 'Fake', 'chat_type': 'group',
                     'last_seen_at': None, 'provenance': {'identity': 'confirmed', 'archive_namespace': ns,
                     'observer_bot_id': '42', 'run_id': str(uuid4()), 'observation_id': str(uuid4()),
                     'confirmed_at': '2026-11-23T12:00:00+00:00'}}
        role = await roles.get_roles(self.sessions, 3)
        payload = {'action': 'bind', 'binding_id': candidate['binding_id'], 'expected_revision': 'candidate',
                   'internal_chat_id': 3, 'expected_chat_revision': role['revision'], 'source': True,
                   'source_action': 'set', 'recipient': True, 'reason': 'Гонка'}
        async def change(bot_id, seen, proceed=None):
            current = await telegram.status(self.sessions, False)
            body = {'action': 'connect', 'token': 'fake:token', 'expected_revision': current['bot_settings_revision']}
            async def get_me(_token):
                seen.set()
                if proceed is not None:
                    await proceed.wait()
                return {'bot_id': bot_id, 'username': None, 'display_name': 'Fake'}
            return await telegram.command(self.sessions, key, str(uuid4()), 'bot', body, get_me_fn=get_me)
        async def bind(entered=None, release=None):
            async def action(db):
                result = await bindings.update_binding(db, payload, 'employee', candidate)
                if entered:
                    entered.set()
                    await release.wait()
                return result
            return await roles.execute(self.sessions, key, str(uuid4()), 'POST:bindings', payload, action)
        seen, proceed = asyncio.Event(), asyncio.Event()
        switch = asyncio.create_task(change('99', seen, proceed))
        await seen.wait()
        async with self.sessions.begin() as blocker:
            await blocker.execute(text('SELECT * FROM telegram_bot_settings FOR UPDATE'))
            proceed.set()
            await asyncio.sleep(0.05)
            first_bind = asyncio.create_task(bind())
            await asyncio.sleep(0.05)
            self.assertFalse(switch.done())
            self.assertFalse(first_bind.done())
        self.assertEqual((await switch)[0], 200)
        self.assertEqual(await first_bind, (409, {'code': 'binding_conflict'}))
        self.assertEqual((await change('42', asyncio.Event()))[0], 200)
        entered, release = asyncio.Event(), asyncio.Event()
        first_bind = asyncio.create_task(bind(entered, release))
        await entered.wait()
        seen = asyncio.Event()
        switch = asyncio.create_task(change('99', seen))
        await asyncio.sleep(0.05)
        self.assertFalse(switch.done())
        release.set()
        self.assertEqual((await first_bind)[0], 200)
        self.assertEqual((await switch)[0], 200)
        async with self.sessions() as db:
            saved = (await db.execute(text('SELECT lifecycle,internal_chat_id FROM telegram_bindings'))).mappings().one()
            self.assertEqual((saved['lifecycle'], saved['internal_chat_id']), ('historical', None))
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_binding_links WHERE unlinked_at IS NULL')), 0)

    async def test_bot_switch_and_existing_binding_take_settings_before_chat(self):
        import asyncio
        import platform_pg_telegram_bindings as bindings
        key = b'k' * 32
        await telegram.initialize_verifier(self.sessions, key)
        ns, binding_id = str(uuid4()), str(uuid4())
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_bot_settings SET bot_id='42',display_name='Fake',token='fake:token'"))
            await db.execute(text("""INSERT INTO telegram_bindings
                (binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,internal_chat_id,linked_at,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-55','42','active',3,now(),'group','{}')"""), {'id': binding_id, 'ns': ns})
            await db.execute(text("""INSERT INTO telegram_binding_links(binding_id,internal_chat_id,linked_at,reason)
                SELECT binding_id,internal_chat_id,linked_at,'Тест' FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid)"""), {'id': binding_id})
        current = await roles.get_roles(self.sessions, 3)
        async with self.sessions() as db:
            binding_revision = str(await db.scalar(text('SELECT revision FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid)'), {'id': binding_id}))
        payload = {'action': 'set_roles', 'binding_id': binding_id, 'expected_revision': binding_revision,
                   'internal_chat_id': 3, 'expected_chat_revision': current['revision'], 'source': True,
                   'source_action': 'set', 'recipient': True, 'reason': 'Гонка'}
        config = await telegram.status(self.sessions, False)
        body = {'action': 'connect', 'token': 'fake:token', 'expected_revision': config['bot_settings_revision']}
        reached, proceed = asyncio.Event(), asyncio.Event()
        async def get_me(_token):
            reached.set()
            await proceed.wait()
            return {'bot_id': '99', 'username': None, 'display_name': 'Fake'}
        switch = asyncio.create_task(telegram.command(self.sessions, key, str(uuid4()), 'bot', body, get_me_fn=get_me))
        await reached.wait()
        async with self.sessions.begin() as blocker:
            await blocker.execute(text('SELECT * FROM telegram_bot_settings FOR UPDATE'))
            proceed.set()
            await asyncio.sleep(0.05)
            async def action(db):
                return await bindings.update_binding(db, payload, 'employee', None)
            update = asyncio.create_task(roles.execute(self.sessions, key, str(uuid4()), 'POST:bindings', payload, action))
            await asyncio.sleep(0.05)
            self.assertFalse(update.done())
            async with self.sessions.begin() as probe:
                self.assertEqual(await probe.scalar(text('SELECT id FROM chats WHERE id=3 FOR UPDATE NOWAIT')), 3)
        self.assertEqual((await asyncio.wait_for(switch, 5))[0], 200)
        self.assertEqual(await asyncio.wait_for(update, 5), (409, {'code': 'revision_conflict'}))
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT lifecycle FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid)'), {'id': binding_id}), 'historical')

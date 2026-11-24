"""Read-only incoming archive tests using temporary files and disposable PostgreSQL."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from starlette.datastructures import QueryParams

import platform_pg_telegram as telegram
import platform_pg_telegram_incoming as incoming
import test_telegram_stage3_roles as previous

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'telegram-collector'))
import collector


@unittest.skipUnless(previous.URL.endswith('/telegram_stage1_synthetic_20261123'), 'requires explicitly named isolated database')
class StageFive(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = previous.StageThree.asyncSetUp
    asyncTearDown = previous.StageThree.asyncTearDown

    async def make_archive(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        store = root / 'archive'
        store.mkdir()
        namespace = str(uuid4())
        registry = root / 'registry.json'
        registry.write_text(json.dumps({'version': 1, 'archives': [{'archive_namespace': namespace,
            'root': str(store), 'label': 'test', 'role': 'active'}]}))
        registry.chmod(0o600)
        env = patch.dict(os.environ, {'TRADING_TELEGRAM_ARCHIVE_REGISTRY': str(registry)})
        env.start()
        self.addCleanup(env.stop)
        writer = collector.Collector(store, ZoneInfo('UTC'), object())
        return store, namespace, writer

    def event(self, uid, kind='message', *, chat=-42, mid=9, **fields):
        return {'update_id': uid, kind: {'message_id': mid, 'date': 1700000000,
                'chat': {'id': chat, 'type': 'group', 'title': 'Fake'}, **fields}}

    async def test_pagination_versions_conflict_and_read_only(self):
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(1, text='original'))
        writer.accept(self.event(2, 'edited_message', edit_date=1700000100, text='edited'))
        writer.accept(self.event(3, 'edited_message', text='undated', media_group_id='album'))
        writer.accept(self.event(2, 'edited_message', edit_date=1700000100, text='alternative'))
        before = {p.relative_to(store): p.read_bytes() for p in store.rglob('*') if p.is_file()}
        binding_id = str(uuid5(UUID(ns), 'chat:-42'))
        first = await incoming.list_messages(self.sessions, binding_id, QueryParams({'archive_namespace': ns, 'limit': '1'}))
        self.assertEqual(first['items'][0]['text'], 'original')
        second = await incoming.list_messages(self.sessions, binding_id, QueryParams({'archive_namespace': ns, 'limit': '1', 'cursor': first['next_cursor']}))
        third = await incoming.list_messages(self.sessions, binding_id, QueryParams({'archive_namespace': ns, 'limit': '1', 'cursor': second['next_cursor']}))
        self.assertEqual([second['items'][0]['text'], third['items'][0]['text']], ['undated', 'edited'])
        self.assertEqual(third['items'][0]['conflict'], 'detected')
        self.assertEqual(third['items'][0]['current_version_confidence'], 'preliminary')
        self.assertEqual(third['items'][0]['provenance']['identity'], 'unknown')
        proof = incoming.conflicts(third['items'][0]['observation_id'], QueryParams({'archive_namespace': ns}))
        self.assertEqual(hashlib.sha256(proof['original_update_json'].encode()).hexdigest(), proof['original_sha256'])
        self.assertEqual(hashlib.sha256(proof['alternatives'][0]['update_json'].encode()).hexdigest(), proof['alternatives'][0]['sha256'])
        self.assertIn('alternative', proof['alternatives'][0]['update_json'])
        with self.assertRaises(telegram.TelegramError) as error:
            await incoming.list_messages(self.sessions, binding_id, QueryParams({'archive_namespace': ns, 'limit': '2', 'cursor': first['next_cursor']}))
        self.assertEqual(error.exception.code, 'invalid_cursor')
        self.assertEqual(before, {p.relative_to(store): p.read_bytes() for p in store.rglob('*') if p.is_file()})

    async def test_file_states_hash_version_and_safe_download(self):
        store, ns, writer = await self.make_archive()
        message = self.event(10, document={'file_id': 'fake', 'file_name': 'Тест.txt', 'mime_type': 'text/plain', 'file_size': 3})
        writer.accept(message)
        binding_id = str(uuid5(UUID(ns), 'chat:-42'))
        async def row():
            return (await incoming.list_messages(self.sessions, binding_id, QueryParams({'archive_namespace': ns})))['items'][0]
        original = await row()
        self.assertEqual(original['files'][0]['state'], 'pending')
        file_path = store / 'files' / 'fake.txt'
        file_path.parent.mkdir()
        file_path.write_bytes(b'abc')
        state_path = store / '_состояние' / 'файлы' / '10.json'
        state = {'update_id': 10, 'state': 'saved', 'path': 'files/fake.txt', 'sha256': hashlib.sha256(b'abc').hexdigest(),
                 'expected_size': None, 'original_name': 'Тест.txt'}
        collector.save_json(state_path, state)
        saved = await row()
        file = saved['files'][0]
        self.assertEqual((file['state'], file['size_bytes']), ('saved', 3))
        self.assertNotEqual(original['revision'], saved['revision'])
        query = QueryParams({'archive_namespace': ns, 'file_version_ref': file['file_version_ref']})
        copy, metadata = incoming.download(saved['observation_id'], file['file_id'], query)
        try:
            file_path.write_bytes(b'bad')
            self.assertEqual(copy.read(), b'abc')
        finally:
            copy.close()
        self.assertEqual((await row())['files'][0]['state'], 'corrupt')
        with self.assertRaises(telegram.TelegramError) as error:
            incoming.download(saved['observation_id'], file['file_id'], query)
        self.assertEqual(error.exception.code, 'file_not_available')
        file_path.unlink()
        file_path.symlink_to('/etc/passwd')
        self.assertEqual((await row())['files'][0]['state'], 'corrupt')
        collector.save_json(state_path, {**state, 'path': '../escape'})
        self.assertEqual((await row())['files'][0]['state'], 'corrupt')
        for status in ('error', 'unavailable', 'corrupt'):
            collector.save_json(state_path, {**state, 'state': status})
            self.assertEqual((await row())['files'][0]['state'], status)

    async def test_http_download_headers_access_and_namespaces(self):
        from fastapi import FastAPI, HTTPException, Request
        from httpx import ASGITransport, AsyncClient
        import fastapi_pg_telegram as api
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(10, document={'file_id': 'fake', 'file_name': 'Тест.txt', 'mime_type': 'text/plain'}))
        path = store / 'files' / 'fake'
        path.parent.mkdir()
        path.write_bytes(b'abc')
        collector.save_json(store / '_состояние' / 'файлы' / '10.json', {'update_id': 10, 'state': 'saved',
            'path': 'files/fake', 'sha256': hashlib.sha256(b'abc').hexdigest(), 'expected_size': 3})
        async def access(request: Request):
            if request.headers.get('x-employee') != 'yes':
                raise HTTPException(401)
            request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access))
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        prefix = api.PREFIX
        params = {'archive_namespace': ns}
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            path_messages = prefix + '/chats/' + binding + '/messages'
            self.assertEqual((await client.get(path_messages, params=params)).status_code, 401)
            headers = {'x-employee': 'yes'}
            response = await client.get(path_messages, params=params, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            row = response.json()['items'][0]
            item = row['files'][0]
            url = prefix + '/messages/' + row['observation_id'] + '/files/' + item['file_id']
            download = await client.get(url, params={**params, 'file_version_ref': item['file_version_ref']}, headers=headers)
            self.assertEqual((download.status_code, download.content), (200, b'abc'))
            self.assertEqual(download.headers['cache-control'], 'no-store')
            self.assertEqual(download.headers['content-length'], '3')
            self.assertTrue(download.headers['content-disposition'].startswith('attachment;'))
            self.assertNotIn(str(store), str(download.headers))
            self.assertEqual((await client.get(url, params=params, headers=headers)).status_code, 422)
            self.assertEqual((await client.get(url, params={**params, 'file_version_ref': str(uuid4())}, headers=headers)).status_code, 409)
            self.assertEqual((await client.get(path_messages, params={'archive_namespace': str(uuid4())}, headers=headers)).status_code, 404)

    async def test_alternative_from_other_chat_does_not_become_empty_history(self):
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(50, chat=-42, text='original'))
        writer.accept(self.event(50, chat=-99, text='conflict'))
        alternate = str(uuid5(UUID(ns), 'chat:-99'))
        with self.assertRaises(telegram.TelegramError) as error:
            await incoming.list_messages(self.sessions, alternate, QueryParams({'archive_namespace': ns}))
        self.assertEqual((error.exception.status, error.exception.code), (409, 'archive_collision'))

    async def test_zero_missing_and_size_mismatch_are_not_saved(self):
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(11, document={'file_id': 'fake', 'file_name': 'f.txt'}))
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        path = store / 'file'
        path.write_bytes(b'')
        state_path = store / '_состояние' / 'файлы' / '11.json'
        state = {'update_id': 11, 'state': 'saved', 'path': 'file', 'sha256': hashlib.sha256(b'').hexdigest(), 'expected_size': None}
        collector.save_json(state_path, state)
        async def status():
            return (await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns})))['items'][0]['files'][0]['state']
        self.assertEqual(await status(), 'corrupt')
        path.write_bytes(b'abc')
        collector.save_json(state_path, {**state, 'sha256': hashlib.sha256(b'abc').hexdigest(), 'expected_size': 4})
        self.assertEqual(await status(), 'corrupt')
        path.unlink()
        self.assertEqual(await status(), 'unavailable')

    async def test_historical_namespace_isolated_and_previous_link_retained(self):
        from sqlalchemy import text
        import platform_pg_telegram_bindings as bindings
        root, ns_a, writer_a = await self.make_archive()
        other = root.parent / 'archive-b'
        other.mkdir()
        ns_b = str(uuid4())
        writer_b = collector.Collector(other, ZoneInfo('UTC'), object())
        writer_a.accept(self.event(1, chat=-9007199254740993, text='history A'))
        writer_b.accept(self.event(2, chat=-9007199254740993, text='history B'))
        registry = root.parent / 'registry.json'
        registry.write_text(json.dumps({'version': 1, 'archives': [
            {'archive_namespace': ns_a, 'root': str(root), 'label': 'A', 'role': 'historical'},
            {'archive_namespace': ns_b, 'root': str(other), 'label': 'B', 'role': 'active'}]}))
        binding_a = str(uuid5(UUID(ns_a), 'chat:-9007199254740993'))
        async with self.sessions.begin() as db:
            provenance = json.dumps({'identity': 'confirmed', 'archive_namespace': ns_a, 'observer_bot_id': '42',
                                     'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'})
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,
                lifecycle,chat_type,provenance) VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-9007199254740993',
                '42','historical','group',CAST(:provenance AS jsonb))"""), {'id': binding_a, 'ns': ns_a, 'provenance': provenance})
            await db.execute(text("""INSERT INTO telegram_binding_links(binding_id,internal_chat_id,linked_at,unlinked_at,reason)
                VALUES (CAST(:id AS uuid),3,now()-interval '1 hour',now(),'Смена')"""), {'id': binding_a})
        historical = await bindings.list_bindings(self.sessions, QueryParams({'scope': 'history', 'internal_chat_id': '3'}))
        self.assertEqual(historical['items'][0]['historical_links'][0]['internal_chat_id'], 3)
        self.assertIsNone(historical['items'][0]['current_link'])
        a = await incoming.list_messages(self.sessions, binding_a, QueryParams({'archive_namespace': ns_a}))
        self.assertEqual(a['items'][0]['text'], 'history A')
        binding_b = str(uuid5(UUID(ns_b), 'chat:-9007199254740993'))
        b = await incoming.list_messages(self.sessions, binding_b, QueryParams({'archive_namespace': ns_b}))
        self.assertEqual(b['items'][0]['text'], 'history B')
        with self.assertRaises(telegram.TelegramError):
            await incoming.list_messages(self.sessions, binding_a, QueryParams({'archive_namespace': ns_b}))

    async def test_download_detects_state_race_and_oversized_file(self):
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(10, document={'file_id': 'fake', 'file_name': 'a.txt'}))
        path = store / 'file'
        path.write_bytes(b'abc')
        state_path = store / '_состояние' / 'файлы' / '10.json'
        state = {'update_id': 10, 'state': 'saved', 'path': 'file', 'sha256': hashlib.sha256(b'abc').hexdigest(), 'expected_size': 3}
        collector.save_json(state_path, state)
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        row = (await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns})))['items'][0]
        item = row['files'][0]
        real_state = incoming._state
        count = 0
        def changing(root, uid):
            nonlocal count
            count += 1
            value = real_state(root, uid)
            return {**value, 'state': 'error'} if count >= 4 else value
        with patch.object(incoming, '_state', side_effect=changing):
            with self.assertRaises(telegram.TelegramError) as error:
                incoming.download(row['observation_id'], item['file_id'], QueryParams({'archive_namespace': ns, 'file_version_ref': item['file_version_ref']}))
            self.assertEqual(error.exception.code, 'file_not_available')
        with path.open('wb') as stream:
            stream.truncate(incoming.MAX_FILE + 1)
        collector.save_json(state_path, {**state, 'expected_size': None})
        row = (await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns})))['items'][0]
        self.assertEqual(row['files'][0]['state'], 'corrupt')

    async def test_archive_io_errors_are_unavailable_not_corrupt(self):
        import errno
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(10, document={'file_id': 'fake', 'file_name': 'a.txt'}))
        (store / 'file').write_bytes(b'abc')
        collector.save_json(store / '_состояние' / 'файлы' / '10.json', {'update_id': 10, 'state': 'saved',
            'path': 'file', 'sha256': hashlib.sha256(b'abc').hexdigest(), 'expected_size': 3})
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        row = (await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns})))['items'][0]
        file = row['files'][0]
        real_open = os.open
        for number in (errno.EACCES, errno.EIO):
            def failing(path, flags, *args, **kwargs):
                if path == 'file':
                    raise OSError(number, 'synthetic failure')
                return real_open(path, flags, *args, **kwargs)
            with patch.object(incoming.os, 'open', side_effect=failing):
                with self.assertRaises(telegram.TelegramError) as error:
                    await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns}))
                self.assertEqual((error.exception.status, error.exception.code), (503, 'archive_unavailable'))
                with self.assertRaises(telegram.TelegramError) as error:
                    incoming.download(row['observation_id'], file['file_id'], QueryParams({'archive_namespace': ns, 'file_version_ref': file['file_version_ref']}))
                self.assertEqual((error.exception.status, error.exception.code), (503, 'archive_unavailable'))

    async def test_incoming_reads_pin_the_selected_schema(self):
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        import platform_pg_chats as chats
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(1))
        engine = create_async_engine(previous.URL, hide_parameters=True,
            connect_args={'server_settings': {'search_path': self.schema + ', pg_catalog'}})
        self.addAsyncCleanup(engine.dispose)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        seen = []
        original = chats.pin_schema
        async def checked(connection):
            await original(connection)
            seen.append(await connection.scalar(text("SELECT current_setting('search_path')")))
        with patch.object(chats, 'pin_schema', side_effect=checked):
            binding = str(uuid5(UUID(ns), 'chat:-42'))
            result = await incoming.list_messages(sessions, binding, QueryParams({'archive_namespace': ns}))
        self.assertEqual(len(result['items']), 1)
        self.assertGreaterEqual(len(seen), 2)
        self.assertTrue(all(value == self.schema for value in seen))

    async def test_bad_filters_dates_cursors_and_missing_items(self):
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(1, text='fake'))
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        for parameters in ({}, {'archive_namespace': 'invalid'}, {'archive_namespace': ns, 'limit': '0'},
                           {'archive_namespace': ns, 'unexpected': 'x'}, {'archive_namespace': ns, 'date_from': '2026-02-30'},
                           {'archive_namespace': ns, 'date_from': '2026-02-02', 'date_to': '2026-01-01'},
                           {'archive_namespace': ns, 'cursor': 'invalid'}):
            with self.subTest(parameters=parameters), self.assertRaises(telegram.TelegramError) as error:
                await incoming.list_messages(self.sessions, binding, QueryParams(parameters))
            self.assertEqual(error.exception.status, 422)
        self.assertEqual((await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns, 'date_from': '2030-01-01'})))['items'], [])
        for value, status in (('bad', 422), (str(uuid4()), 404)):
            with self.assertRaises(telegram.TelegramError) as error:
                await incoming.list_messages(self.sessions, value, QueryParams({'archive_namespace': ns}))
            self.assertEqual(error.exception.status, status)
        unknown = str(uuid4())
        with self.assertRaises(telegram.TelegramError) as error:
            incoming.conflicts(unknown, QueryParams({'archive_namespace': ns}))
        self.assertEqual(error.exception.code, 'archive_item_not_found')
        with self.assertRaises(telegram.TelegramError) as error:
            incoming.download(unknown, str(uuid4()), QueryParams({'archive_namespace': ns, 'file_version_ref': str(uuid4())}))
        self.assertEqual(error.exception.code, 'archive_item_not_found')
        store.rename(store.parent / 'not-available')
        with self.assertRaises(telegram.TelegramError) as error:
            await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns}))
        self.assertEqual((error.exception.status, error.exception.code), (503, 'archive_unavailable'))

    async def test_conflict_pages_and_corrupt_proof_fail_closed(self):
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(2, text='original'))
        writer.accept(self.event(2, text='alternative one'))
        writer.accept(self.event(2, text='alternative two'))
        obs = str(uuid5(UUID(ns), 'version:2'))
        page = incoming.conflicts(obs, QueryParams({'archive_namespace': ns, 'limit': '1'}))
        self.assertEqual(len(page['alternatives']), 1)
        next_page = incoming.conflicts(obs, QueryParams({'archive_namespace': ns, 'limit': '1', 'cursor': page['next_cursor']}))
        self.assertEqual(len(next_page['alternatives']), 1)
        self.assertNotEqual(page['alternatives'][0]['sha256'], next_page['alternatives'][0]['sha256'])
        with self.assertRaises(telegram.TelegramError) as error:
            incoming.conflicts(obs, QueryParams({'archive_namespace': ns, 'limit': '2', 'cursor': page['next_cursor']}))
        self.assertEqual(error.exception.code, 'invalid_cursor')
        proof = next((store / '_состояние' / 'конфликты').glob('*.json'))
        data = json.loads(proof.read_text())
        data['update']['update_id'] = 999
        proof.write_text(json.dumps(data))
        with self.assertRaises(telegram.TelegramError) as error:
            incoming.conflicts(obs, QueryParams({'archive_namespace': ns}))
        self.assertEqual(error.exception.code, 'archive_unavailable')
        data['update']['update_id'] = 2
        data['original_sha256'] = '0' * 64
        proof.write_text(json.dumps(data))
        with self.assertRaises(telegram.TelegramError) as error:
            incoming.conflicts(obs, QueryParams({'archive_namespace': ns}))
        self.assertEqual(error.exception.code, 'archive_unavailable')

    async def test_unsupported_and_conflicted_files_cannot_download(self):
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(1, game={'title': 'unsupported'}))
        writer.accept(self.event(2, mid=10, document={'file_id': 'fake', 'file_name': 'a.txt'}))
        writer.accept(self.event(2, mid=10, document={'file_id': 'fake', 'file_name': 'b.txt'}))
        (store / 'file').write_bytes(b'abc')
        collector.save_json(store / '_состояние' / 'файлы' / '2.json', {'update_id': 2, 'state': 'saved',
            'path': 'file', 'sha256': hashlib.sha256(b'abc').hexdigest(), 'expected_size': 3})
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        items = (await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns})))['items']
        self.assertEqual(items[0]['files'][0]['state'], 'unsupported')
        self.assertIsNone(items[0]['files'][0]['file_id'])
        f = items[1]['files'][0]
        with self.assertRaises(telegram.TelegramError) as error:
            incoming.download(items[1]['observation_id'], f['file_id'], QueryParams({'archive_namespace': ns, 'file_version_ref': f['file_version_ref']}))
        self.assertEqual((error.exception.status, error.exception.code), (409, 'archive_collision'))
        collector.save_json(store / '_состояние' / 'файлы' / '2.json', {'update_id': 2, 'state': 'unsupported'})
        updated = (await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns})))['items'][1]
        self.assertEqual(updated['files'][0]['state'], 'unsupported')
        self.assertIsNone(updated['files'][0]['file_id'])

    async def test_special_file_never_blocks_or_becomes_downloadable(self):
        import asyncio
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(10, document={'file_id': 'fake', 'file_name': 'fifo'}))
        os.mkfifo(store / 'pipe')
        collector.save_json(store / '_состояние' / 'файлы' / '10.json', {'update_id': 10, 'state': 'saved',
            'path': 'pipe', 'sha256': hashlib.sha256(b'fake').hexdigest(), 'expected_size': None})
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        result = await asyncio.wait_for(incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns})), 3)
        self.assertEqual(result['items'][0]['files'][0]['state'], 'corrupt')

    async def test_special_event_is_safe_archive_error(self):
        import asyncio
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(10, text='valid'))
        event_path = store / '_события' / '10.json'
        event_path.unlink()
        os.mkfifo(event_path)
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        with self.assertRaises(telegram.TelegramError) as error:
            await asyncio.wait_for(incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns})), 3)
        self.assertEqual((error.exception.status, error.exception.code), (503, 'archive_unavailable'))

    async def test_late_original_and_rebound_binding_do_not_reattribute_events(self):
        from sqlalchemy import text
        import platform_pg_telegram_bindings as bindings
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(1, 'edited_message', edit_date=1700000100, text='edit came first'))
        writer.accept(self.event(9, text='original arrived later'))
        binding_id = str(uuid5(UUID(ns), 'chat:-42'))
        provenance = json.dumps({'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
            'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'})
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_bot_settings SET bot_id='42',display_name='Fake',token='fake:token'"))
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,
                lifecycle,internal_chat_id,linked_at,chat_type,provenance) VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),
                '-42','42','active',2,now(),'group',CAST(:provenance AS jsonb))"""), {'id': binding_id, 'ns': ns, 'provenance': provenance})
            await db.execute(text("""INSERT INTO telegram_binding_links(binding_id,internal_chat_id,linked_at,unlinked_at,reason)
                VALUES (CAST(:id AS uuid),3,now()-interval '2 hours',now()-interval '1 hour','Отвязка')"""), {'id': binding_id})
            await db.execute(text("""INSERT INTO telegram_binding_links(binding_id,internal_chat_id,linked_at,reason)
                SELECT binding_id,internal_chat_id,linked_at,'Новая связь' FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid)"""), {'id': binding_id})
        entry = (await bindings.list_bindings(self.sessions, QueryParams({'scope': 'all'})))['items'][0]
        self.assertEqual(entry['current_link']['internal_chat_id'], 2)
        self.assertEqual(entry['historical_links'][0]['internal_chat_id'], 3)
        rows = (await incoming.list_messages(self.sessions, binding_id, QueryParams({'archive_namespace': ns})))['items']
        self.assertEqual([row['text'] for row in rows], ['original arrived later', 'edit came first'])
        self.assertEqual([row['current_version'] for row in rows], [False, True])
        self.assertTrue(all('internal_chat_id' not in row for row in rows))

    async def test_file_version_identity_and_malformed_state(self):
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(20, photo=[{'file_id': 'small', 'width': 1, 'height': 1},
                                          {'file_id': 'large', 'width': 2, 'height': 2}],
                                 **{'from': {'first_name': 'Alice', 'last_name': 'Example'}}))
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        async def first():
            return (await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns})))['items'][0]
        item = await first()
        file = item['files'][0]
        self.assertEqual(item['author'], 'Alice Example')
        self.assertEqual(file['file_id'], str(uuid5(UUID(ns), 'file:20')))
        self.assertEqual(file['file_version_ref'], str(uuid5(UUID(ns), 'file-version:20:pending')))
        state_path = store / '_состояние' / 'файлы' / '20.json'
        collector.save_json(state_path, {'update_id': 20, 'state': 'error'})
        item = await first()
        self.assertEqual(item['files'][0]['file_version_ref'], str(uuid5(UUID(ns), 'file-version:20:missing')))
        collector.save_json(state_path, {'update_id': True, 'state': 'saved'})
        with self.assertRaises(telegram.TelegramError) as error:
            await first()
        self.assertEqual(error.exception.code, 'archive_unavailable')

    async def test_http_conflict_and_sanitized_server_failures(self):
        from fastapi import FastAPI, Request
        from httpx import ASGITransport, AsyncClient
        import fastapi_pg_telegram as api
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(1, text='original'))
        writer.accept(self.event(1, text='alternate'))
        async def access(request: Request):
            request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access))
        obs = str(uuid5(UUID(ns), 'version:1'))
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            url = api.PREFIX + '/archive-conflicts/' + obs
            response = await client.get(url, params={'archive_namespace': ns})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(len(response.json()['alternatives']), 1)
            for name, route in [('list_messages', api.PREFIX + '/chats/' + str(uuid4()) + '/messages'),
                                ('conflicts', url), ('download', api.PREFIX + '/messages/' + obs + '/files/' + str(uuid4()))]:
                with patch.object(incoming, name, side_effect=RuntimeError('secret path')):
                    response = await client.get(route, params={'archive_namespace': ns})
                    self.assertEqual(response.status_code, 503)
                    self.assertEqual(response.json()['code'], 'archive_unavailable')
                    self.assertNotIn('secret', response.text)

    async def test_file_replaced_while_copying_is_rejected(self):
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(30, document={'file_id': 'fake', 'file_name': 'x'}))
        target = store / 'file'
        target.write_bytes(b'abc')
        collector.save_json(store / '_состояние' / 'файлы' / '30.json', {'update_id': 30, 'state': 'saved',
            'path': 'file', 'sha256': hashlib.sha256(b'abc').hexdigest(), 'expected_size': 3})
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        row = (await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns})))['items'][0]
        file = row['files'][0]
        original_read = os.read
        calls = 0
        def replace_on_read(fd, size):
            nonlocal calls
            data = original_read(fd, size)
            calls += 1
            if data and calls == 3:
                other = store / 'replacement'
                other.write_bytes(b'xyz')
                other.replace(target)
            return data
        with patch.object(incoming.os, 'read', side_effect=replace_on_read):
            with self.assertRaises(telegram.TelegramError) as error:
                incoming.download(row['observation_id'], file['file_id'], QueryParams({'archive_namespace': ns, 'file_version_ref': file['file_version_ref']}))
        self.assertEqual(error.exception.code, 'file_not_available')

    async def test_page_can_advance_after_new_events_and_cursor_checks_position(self):
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(1, mid=10, text='first'))
        writer.accept(self.event(2, mid=11, text='second'))
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        filters = {'binding_id': binding, 'archive_namespace': ns, 'limit': 1, 'date_from': None, 'date_to': None}
        page = await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns, 'limit': '1'}))
        writer.accept(self.event(3, mid=12, text='later'))
        page2 = await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns, 'limit': '1', 'cursor': page['next_cursor']}))
        page3 = await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns, 'limit': '1', 'cursor': page2['next_cursor']}))
        self.assertEqual([page['items'][0]['text'], page2['items'][0]['text'], page3['items'][0]['text']], ['first', 'second', 'later'])
        bad_cursor = incoming._cursor(filters, ['wrong'])
        with self.assertRaises(telegram.TelegramError) as error:
            await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns, 'limit': '1', 'cursor': bad_cursor}))
        self.assertEqual(error.exception.code, 'invalid_cursor')

    async def test_corrupt_file_metadata_and_header_values_are_never_trusted(self):
        store, ns, writer = await self.make_archive()
        writer.accept(self.event(4, document={'file_id': 'fake', 'file_name': '../unsafe\rname.txt',
                                             'mime_type': 'text/plain\r\nX-Fake: yes'}))
        state_path = store / '_состояние' / 'файлы' / '4.json'
        (store / 'file').write_bytes(b'abc')
        state = {'update_id': 4, 'state': 'saved', 'path': 'file', 'sha256': hashlib.sha256(b'abc').hexdigest(), 'expected_size': 3}
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        async def file():
            return (await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns})))['items'][0]['files'][0]
        collector.save_json(state_path, state)
        safe = await file()
        self.assertEqual(safe['name'], 'unsafe_name.txt')
        self.assertIsNone(safe['mime_type'])
        for update in ({'sha256': 'not-a-hash'}, {'expected_size': True}, {'expected_size': incoming.MAX_FILE + 1},
                       {'path': '/absolute'}, {'path': 'file/child'}):
            collector.save_json(state_path, {**state, **update})
            self.assertEqual((await file())['state'], 'corrupt')

    async def test_near_limit_update_and_conflict_allow_envelope_overhead(self):
        import platform_pg_telegram_archive as archive
        store, ns, writer = await self.make_archive()
        update = self.event(7, text='')
        overhead = len(archive._canonical(update))
        update['message']['text'] = 'a' * (archive.MAX_EVENT - overhead)
        self.assertEqual(len(archive._canonical(update)), archive.MAX_EVENT)
        writer.accept(update)
        alternative = self.event(7, text='b' + update['message']['text'][1:])
        writer.accept(alternative)
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        result = await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns}))
        self.assertEqual(len(result['items'][0]['text']), len(update['message']['text']))
        proof = incoming.conflicts(result['items'][0]['observation_id'], QueryParams({'archive_namespace': ns}))
        self.assertEqual(hashlib.sha256(proof['original_update_json'].encode()).hexdigest(), proof['original_sha256'])
        self.assertEqual(hashlib.sha256(proof['alternatives'][0]['update_json'].encode()).hexdigest(), proof['alternatives'][0]['sha256'])

    async def test_raw_webhook_with_expanding_numbers_and_conflict_is_readable(self):
        import platform_pg_telegram_archive as archive
        store, ns, writer = await self.make_archive()
        raw = ('{"update_id":8,"message":{"message_id":9,"date":1700000000,'
               '"chat":{"id":-42,"type":"group","title":"Fake"},"text":"original"},'
               '"extra":[' + ','.join(['1e15'] * 250000) + ']}').encode('utf-8')
        self.assertLessEqual(len(raw), archive.MAX_EVENT)
        update = json.loads(raw)
        self.assertGreater(len(archive._canonical(update)), archive.MAX_EVENT)
        writer.accept(update)
        alternative = json.loads(raw)
        alternative['message']['text'] = 'changed'
        writer.accept(alternative)
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        page = await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns}))
        self.assertEqual(page['items'][0]['text'], 'original')
        proof = incoming.conflicts(page['items'][0]['observation_id'], QueryParams({'archive_namespace': ns}))
        self.assertGreater(len(proof['original_update_json'].encode()), archive.MAX_EVENT)
        self.assertEqual(hashlib.sha256(proof['original_update_json'].encode()).hexdigest(), proof['original_sha256'])
        self.assertEqual(hashlib.sha256(proof['alternatives'][0]['update_json'].encode()).hexdigest(), proof['alternatives'][0]['sha256'])

    async def test_missing_message_dates_keep_microsecond_cursor_order(self):
        store, ns, writer = await self.make_archive()
        a = self.event(1, mid=2, text='earlier')
        b = self.event(2, mid=1, text='later')
        del a['message']['date']
        del b['message']['date']
        collector.save_json(store / '_события' / '1.json', {'received_at': '9999-12-30T00:00:00.000001+00:00', 'update': a})
        collector.save_json(store / '_события' / '2.json', {'received_at': '9999-12-30T00:00:00.000002+00:00', 'update': b})
        binding = str(uuid5(UUID(ns), 'chat:-42'))
        first = await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns, 'limit': '1'}))
        second = await incoming.list_messages(self.sessions, binding, QueryParams({'archive_namespace': ns, 'limit': '1', 'cursor': first['next_cursor']}))
        self.assertEqual([first['items'][0]['text'], second['items'][0]['text']], ['earlier', 'later'])
        self.assertIsNone(first['items'][0]['original_at'])

    async def test_existing_write_routes_fail_closed_on_large_body_missing_key_and_storage(self):
        from fastapi import FastAPI, Request
        from httpx import ASGITransport, AsyncClient
        import fastapi_pg_telegram as api
        import platform_pg_telegram_roles as roles
        await telegram.initialize_verifier(self.sessions, b'k' * 32)
        async def access(request: Request):
            request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access))
        headers = {'idempotency-key': str(uuid4())}
        current = await roles.get_roles(self.sessions, 3)
        role_body = {'source': True, 'source_action': 'set', 'recipient': True,
                     'expected_revision': current['revision'], 'reason': 'test'}
        route_body = {'recipient_ids': [], 'expected_revision': 'revision'}
        binding_body = {'action': 'bind', 'binding_id': str(uuid4()), 'expected_revision': 'revision',
                        'internal_chat_id': 3, 'expected_chat_revision': current['revision'], 'source': True,
                        'source_action': 'set', 'recipient': True, 'reason': 'test'}
        endpoints = [('PUT', '/routes/1', route_body), ('PUT', '/internal-chats/3/roles', role_body),
                     ('POST', '/bindings', binding_body)]
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            for method, endpoint, body in endpoints:
                path = api.PREFIX + endpoint
                oversized = await client.request(method, path, content=b' ' * 1000001,
                    headers={**headers, 'content-type': 'application/json'})
                self.assertEqual((oversized.status_code, oversized.json()['code']), (413, 'request_too_large'))
                with patch.object(telegram, 'load_key', side_effect=OSError('private key path')):
                    denied = await client.request(method, path, json=body, headers=headers)
                    self.assertEqual((denied.status_code, denied.json()['code']), (503, 'storage_unavailable'))
                    self.assertNotIn('private key path', denied.text)
                with patch.object(telegram, 'load_key', return_value=b'k' * 32), patch.object(roles, 'execute', side_effect=OSError('private database detail')):
                    failed = await client.request(method, path, json=body, headers=headers)
                    self.assertEqual((failed.status_code, failed.json()['code']), (503, 'storage_unavailable'))
                    self.assertNotIn('private database detail', failed.text)
            with patch.object(api.roles, 'sources', side_effect=telegram.TelegramError(422, 'invalid_cursor')):
                response = await client.get(api.PREFIX + '/sources')
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid_cursor'))
            with patch.object(api.roles, 'sources', side_effect=OSError('internal path')):
                response = await client.get(api.PREFIX + '/sources')
                self.assertEqual((response.status_code, response.json()['code']), (503, 'storage_unavailable'))
                self.assertNotIn('internal path', response.text)
            missing = await client.get(api.PREFIX + '/internal-chats/9999/roles')
            self.assertEqual(missing.status_code, 404)
            with patch.object(api.roles, 'get_roles', side_effect=OSError('private')):
                response = await client.get(api.PREFIX + '/internal-chats/3/roles')
                self.assertEqual((response.status_code, response.json()['code']), (503, 'storage_unavailable'))
            with patch.object(api.routes, 'get_route', side_effect=OSError('private')):
                response = await client.get(api.PREFIX + '/routes/1')
                self.assertEqual((response.status_code, response.json()['code']), (503, 'storage_unavailable'))

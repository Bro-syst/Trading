"""Isolated message preparation; no Telegram network or delivery."""
import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from starlette.datastructures import QueryParams

import platform_pg_telegram as telegram
import platform_pg_telegram_bindings as bindings
import platform_pg_telegram_files as files
import platform_pg_telegram_preview as preview
import platform_pg_telegram_roles as roles
import test_telegram_stage3_roles as previous


@unittest.skipUnless(previous.URL, 'requires an explicitly configured synthetic database')
class StageSix(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = make_url(previous.URL)
        if (url.drivername != 'postgresql+asyncpg' or url.host not in ('127.0.0.1', 'localhost', '::1')
                or not url.database or 'synthetic' not in url.database.lower()):
            raise RuntimeError('requires a local synthetic PostgreSQL database')
        await previous.StageThree.asyncSetUp(self)
    asyncTearDown = previous.StageThree.asyncTearDown

    async def setup_data(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        key = b'k' * 32
        await telegram.initialize_verifier(self.sessions, key)
        binding, ns = str(uuid4()), str(uuid4())
        provenance = {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
                      'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_bot_settings SET bot_id='42',display_name='Fake',token='fake:token'"))
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,
                internal_chat_id,linked_at,telegram_title,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-55','42','active',2,now(),'Fake group','group',CAST(:p AS jsonb))"""),
                {'id': binding, 'ns': ns, 'p': json.dumps(provenance)})
        return root, key, binding

    async def test_upload_replay_integrity_and_preview_parts(self):
        from fastapi import FastAPI, Request
        from httpx import ASGITransport, AsyncClient
        import fastapi_pg_telegram as api
        root, key, binding = await self.setup_data()
        async def access(request: Request):
            request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access, root))
        key_id = str(uuid4())
        headers = {'idempotency-key': key_id}
        body = {'name': 'test.txt', 'mime_type': 'text/plain', 'content_base64': base64.b64encode(b'hello').decode()}
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            with patch.object(telegram, 'load_key', return_value=key):
                saved = await client.post(api.PREFIX + '/message-files', json=body, headers=headers)
                self.assertEqual(saved.status_code, 201, saved.text)
                data = saved.json()['file']
                self.assertEqual((data['size_bytes'], data['sha256'], data['state']), (5, hashlib.sha256(b'hello').hexdigest(), 'available'))
                replay = await client.post(api.PREFIX + '/message-files', json=body, headers=headers)
                self.assertEqual((replay.status_code, replay.json()), (201, saved.json()))
                conflict = await client.post(api.PREFIX + '/message-files', json={**body, 'name': 'other'}, headers=headers)
                self.assertEqual((conflict.status_code, conflict.json()['code']), (409, 'idempotency_conflict'))
            queried = await client.get(api.PREFIX + '/message-files/by-key/' + key_id)
            self.assertEqual(queried.json(), saved.json())
            long_text = 'a' * 4095 + '😀' + 'b'
            payload = {'binding_ids': [binding, str(uuid4())], 'text': long_text, 'file_ids': [data['file_id']],
                       'delivery_mode': 'separate', 'caption_file_id': None}
            response = await client.post(api.PREFIX + '/messages/preview', json=payload)
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result['excluded'][0]['reason_code'], 'not_bound')
            parts = result['recipients'][0]['parts']
            self.assertEqual([p['kind'] for p in parts], ['text', 'text', 'file'])
            self.assertEqual(''.join(p['text'] or '' for p in parts), long_text)
            self.assertEqual(parts[-1]['file']['sha256'], data['sha256'])
            async with self.sessions() as db:
                record = (await db.execute(text('SELECT snapshot,request_body FROM telegram_previews'))).mappings().one()
                self.assertEqual(record['snapshot'], result)
                self.assertEqual(record['request_body'], payload)
                self.assertEqual(await db.scalar(text('SELECT count(*) FROM sends')), 0)
            stored = next((root / 'telegram-notification-files').iterdir())
            stored.write_bytes(b'changed')
            response = await client.get(api.PREFIX + '/message-files/' + data['file_id'])
            self.assertEqual(response.json()['file']['state'], 'corrupt')
            failed = await client.post(api.PREFIX + '/messages/preview', json=payload)
            self.assertEqual((failed.status_code, failed.json()['code']), (409, 'file_not_available'))

    async def test_caption_boundaries_and_snapshot_independent_of_archive(self):
        root, key, binding = await self.setup_data()
        data = {'binding_ids': [binding], 'text': '😀' * 512, 'file_ids': [str(uuid4())],
                'delivery_mode': 'caption', 'caption_file_id': None}
        data['caption_file_id'] = data['file_ids'][0]
        self.assertTrue(preview.valid_preview(data))
        with self.assertRaises(telegram.TelegramError) as error:
            await preview.preview(self.sessions, root, {**data, 'text': data['text'] + 'a'})
        self.assertEqual(error.exception.code, 'caption_too_long')
        payload = {'binding_ids': [binding], 'text': 'hello', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None}
        with patch.object(bindings.archive, 'registry', side_effect=OSError('offline')):
            rows = await bindings.list_bindings(self.sessions, QueryParams())
            self.assertEqual(rows['items'][0]['state'], 'unavailable')
            snapshot = await preview.preview(self.sessions, root, payload)
            self.assertEqual(len(snapshot['recipients']), 1)
            self.assertEqual(snapshot['recipients'][0]['parts'][0]['text'], 'hello')

    async def test_registered_document_scope_replay_and_integrity(self):
        root, key, binding = await self.setup_data()
        from fastapi import FastAPI, Request
        from httpx import ASGITransport, AsyncClient
        import fastapi_pg_telegram as api
        source = root / 'registered.txt'
        source.write_bytes(b'original')
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE terms SET active=1 WHERE id=1'))
            await db.execute(text("""INSERT INTO documents(id,message_id,company_id,name,path,sha256,status)
                VALUES (1,1,1,'registered.txt','registered.txt',:hash,'unverified')"""),
                {'hash': hashlib.sha256(b'original').hexdigest()})
        async def access(request: Request):
            request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access, root))
        payload = {'document_id': 1, 'term_id': 1, 'offer_date': '2020-01-01', 'document_scope': 'offer'}
        key_id = str(uuid4())
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            with patch.object(telegram, 'load_key', return_value=key):
                path = api.PREFIX + '/message-files/from-registered'
                saved = await client.post(path, json=payload, headers={'idempotency-key': key_id})
                self.assertEqual(saved.status_code, 201, saved.text)
                copy = saved.json()['file']
                self.assertEqual(copy['sha256'], hashlib.sha256(b'original').hexdigest())
                source.write_bytes(b'changed')
                replay = await client.post(path, json=payload, headers={'idempotency-key': key_id})
                self.assertEqual((replay.status_code, replay.json()), (201, saved.json()))
                found = await client.get(api.PREFIX + '/message-files/' + copy['file_id'])
                self.assertEqual(found.json()['file']['state'], 'available')
                changed = await client.post(path, json=payload, headers={'idempotency-key': str(uuid4())})
                self.assertEqual((changed.status_code, changed.json()['code']), (409, 'file_not_available'))
                bad_scope = await client.post(path, json={**payload, 'offer_date': '2020-01-02'}, headers={'idempotency-key': str(uuid4())})
                self.assertEqual(bad_scope.status_code, 404)
                conflict = await client.post(path, json={**payload, 'offer_date': '2020-01-02'}, headers={'idempotency-key': key_id})
                self.assertEqual((conflict.status_code, conflict.json()['code']), (409, 'idempotency_conflict'))
                source.write_bytes(b'original')
                fresh = await client.post(path, json=payload, headers={'idempotency-key': str(uuid4())})
                self.assertEqual(fresh.status_code, 201, fresh.text)
                self.assertNotEqual(fresh.json()['file']['file_id'], copy['file_id'])
                self.assertEqual(fresh.json()['file']['sha256'], copy['sha256'])

    async def test_upload_limits_strict_json_and_other_route_limit(self):
        from fastapi import FastAPI, Request
        from httpx import ASGITransport, AsyncClient
        import fastapi_pg_telegram as api
        root, key, binding = await self.setup_data()
        async def access(request: Request):
            request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access, root))
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            headers = {'idempotency-key': str(uuid4()), 'content-type': 'application/json'}
            url = api.PREFIX + '/message-files'
            with patch.object(telegram, 'load_key', return_value=key):
                for bad in (b'{"name":"a","name":"b","mime_type":null,"content_base64":"YQ=="}',
                            b'{"name":"a","mime_type":null,"content_base64":"*"}', b'\xff'):
                    response = await client.post(url, content=bad, headers=headers)
                    self.assertEqual(response.status_code, 422)
                base = json.dumps({'name': 'large.bin', 'mime_type': 'application/octet-stream',
                    'content_base64': base64.b64encode(b'x' * files.MAX_FILE).decode()}, separators=(',', ':')).encode()
                self.assertLess(len(base), 14 * 1024 * 1024)
                exact = base + b' ' * (14 * 1024 * 1024 - len(base))
                accepted = await client.post(url, content=exact, headers=headers)
                self.assertEqual(accepted.status_code, 201, accepted.text)
                self.assertEqual(accepted.json()['file']['size_bytes'], files.MAX_FILE)
                too_big_body = await client.post(url, content=exact + b' ', headers={**headers, 'idempotency-key': str(uuid4())})
                self.assertEqual((too_big_body.status_code, too_big_body.json()['code']), (413, 'request_too_large'))
                over_file = json.dumps({'name': 'too-big', 'mime_type': None,
                    'content_base64': base64.b64encode(b'x' * (files.MAX_FILE + 1)).decode()}).encode()
                denied = await client.post(url, content=over_file, headers={**headers, 'idempotency-key': str(uuid4())})
                self.assertEqual((denied.status_code, denied.json()['code']), (413, 'file_too_large'))
                unrelated = await client.post(api.PREFIX + '/messages/preview', content=b' ' * 1000001,
                                              headers={'content-type': 'application/json'})
                self.assertEqual((unrelated.status_code, unrelated.json()['code']), (413, 'request_too_large'))

    async def test_caption_uses_selected_file_and_stored_snapshot(self):
        root, key, binding = await self.setup_data()
        async def upload(data, name):
            command_key = str(uuid4())
            async def action(db):
                return await files.save_bytes(db, root, command_key, name, None, data)
            return (await roles.execute(self.sessions, key, command_key, 'fixture', {'name': name}, action, success_status=201))[1]['file']
        one, two = await upload(b'first', 'one.txt'), await upload(b'second', 'two.txt')
        payload = {'binding_ids': [binding], 'text': '😀' * 512, 'file_ids': [one['file_id'], two['file_id']],
                   'delivery_mode': 'caption', 'caption_file_id': two['file_id']}
        result = await preview.preview(self.sessions, root, payload)
        parts = result['recipients'][0]['parts']
        self.assertEqual([item['kind'] for item in parts], ['file', 'file_caption'])
        self.assertEqual(parts[1]['text'], payload['text'])
        self.assertEqual(parts[1]['file']['file_id'], two['file_id'])
        self.assertEqual(parts[0]['file']['file_id'], one['file_id'])
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE chats SET name='Renamed' WHERE id=2"))
            before = await db.scalar(text('SELECT snapshot FROM telegram_previews WHERE preview_id=CAST(:id AS uuid)'), {'id': result['preview_id']})
        self.assertEqual(before, result)
        self.assertEqual(before['recipients'][0]['internal_name'], 'Recipient')
        with self.assertRaises(telegram.TelegramError) as error:
            await preview.preview(self.sessions, root, {**payload, 'text': payload['text'] + 'a'})
        self.assertEqual(error.exception.code, 'caption_too_long')
        for invalid in ({**payload, 'text': '\ud800'}, {**payload, 'caption_file_id': str(uuid4())},
                        {**payload, 'binding_ids': [binding, binding]}, {**payload, 'file_ids': [one['file_id']] * 2}):
            with self.assertRaises(telegram.TelegramError) as error:
                await preview.preview(self.sessions, root, invalid)
            self.assertEqual(error.exception.code, 'invalid_request')

    async def test_preview_excludes_all_with_explicit_reasons(self):
        root, key, binding = await self.setup_data()
        other, unbound, unsupported, mismatch = (str(uuid4()) for _ in range(4))
        provenance = json.dumps({'identity': 'confirmed', 'observer_bot_id': '42'})
        ns = str(uuid4())
        async with self.sessions.begin() as db:
            for identifier, bot, chat, internal, kind in ((other, '42', '-1', 3, 'group'),
                    (unbound, '42', '-2', None, 'group'), (unsupported, '42', '-3', 1, 'other'),
                    (mismatch, '99', '-4', 4, 'group')):
                await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,
                    internal_chat_id,linked_at,chat_type,provenance) VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),:chat,:bot,'active',
                    :internal,CASE WHEN CAST(:internal AS bigint) IS NULL THEN NULL ELSE now() END,:kind,CAST(:p AS jsonb))"""),
                    {'id': identifier, 'ns': ns, 'chat': chat, 'bot': bot, 'internal': internal, 'kind': kind, 'p': provenance})
        selection = [other, unbound, unsupported, mismatch, str(uuid4())]
        result = await preview.preview(self.sessions, root, {'binding_ids': selection, 'text': 'test', 'file_ids': [],
                                      'delivery_mode': 'separate', 'caption_file_id': None})
        self.assertEqual(result['recipients'], [])
        self.assertEqual([x['reason_code'] for x in result['excluded']],
                         ['not_recipient', 'not_bound', 'unsupported_chat', 'bot_mismatch', 'not_bound'])
        async with self.sessions() as db:
            stored = await db.scalar(text('SELECT request_body FROM telegram_previews WHERE preview_id=CAST(:id AS uuid)'), {'id': result['preview_id']})
            self.assertEqual(stored['text'], 'test')
            self.assertEqual(stored['binding_ids'], selection)

    async def test_registered_copy_serializes_source_classification_change(self):
        import asyncio
        import threading
        import platform_pg_telegram_incoming as incoming
        root, key, binding = await self.setup_data()
        (root / 'registered.txt').write_bytes(b'original')
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE terms SET active=1 WHERE id=1'))
            await db.execute(text("""INSERT INTO documents(id,message_id,company_id,name,path,sha256,status)
                VALUES (1,1,1,'registered.txt','registered.txt',:hash,'unverified')"""),
                {'hash': hashlib.sha256(b'original').hexdigest()})
            await db.execute(text("INSERT INTO document_classification(document_id,classification) VALUES (1,'company')"))
        body = {'document_id': 1, 'term_id': 1, 'offer_date': '2020-01-01', 'document_scope': 'offer'}
        entered, release = threading.Event(), threading.Event()
        original = incoming._file_data
        def blocked(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('test did not release')
            return original(*args, **kwargs)
        async def action(db):
            return await files.save_registered(db, root, key_id, body)
        key_id = str(uuid4())
        with patch.object(incoming, '_file_data', side_effect=blocked):
            first = asyncio.create_task(roles.execute(self.sessions, key, key_id, 'copy', body, action, success_status=201))
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            async def change():
                async with self.sessions.begin() as db:
                    await db.execute(text("UPDATE documents SET name='changed.txt' WHERE id=1"))
            second = asyncio.create_task(change())
            await asyncio.sleep(0.05)
            self.assertFalse(second.done())
            release.set()
            self.assertEqual((await asyncio.wait_for(first, 5))[0], 201)
            await asyncio.wait_for(second, 5)
        self.assertEqual((await files.get_file(self.sessions, root, command_key=key_id))['file']['name'], 'registered.txt')

    async def test_registered_invoice_scope_and_company_ownership(self):
        root, key, binding = await self.setup_data()
        content = b'document'
        for n in range(1, 5):
            (root / f'doc{n}.txt').write_bytes(content)
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE terms SET active=1 WHERE id=1'))
            await db.execute(text("INSERT INTO companies(id,name,inn_status) VALUES (2,'Other','missing')"))
            await db.execute(text("""INSERT INTO invoices(id,company_id,message_id,data,created_at)
                VALUES (1,1,1,'{}','2020-01-01'),(2,1,1,'{}','2020-01-01'),(3,2,1,'{}','2020-01-01')"""))
            await db.execute(text("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,1,'fixture')"))
            for n, company, invoice in ((1,1,1), (2,1,2), (3,1,3), (4,2,3)):
                await db.execute(text("""INSERT INTO documents(id,message_id,company_id,name,path,sha256,status)
                    VALUES (:id,1,:company,:name,:path,:hash,'unverified')"""),
                    {'id': n, 'company': company, 'name': f'doc{n}.txt', 'path': f'doc{n}.txt', 'hash': hashlib.sha256(content).hexdigest()})
                await db.execute(text("INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (:id,'invoice',:invoice)"),
                                 {'id': n, 'invoice': invoice})
        async def copy(doc, scope):
            payload = {'document_id': doc, 'term_id': 1, 'offer_date': '2020-01-01', 'document_scope': scope}
            command_key = str(uuid4())
            async def action(db):
                return await files.save_registered(db, root, command_key, payload)
            return await roles.execute(self.sessions, key, command_key, 'copy', payload, action, success_status=201)
        self.assertEqual((await copy(1, 'offer'))[0], 201)
        self.assertEqual(await copy(2, 'offer'), (404, {'code': 'not_found'}))
        self.assertEqual((await copy(2, 'company'))[0], 201)
        self.assertEqual(await copy(3, 'company'), (404, {'code': 'not_found'}))
        self.assertEqual(await copy(4, 'company'), (404, {'code': 'not_found'}))

    async def test_known_rollback_cleans_file_unknown_commit_retains_it(self):
        import asyncio
        root, key, binding = await self.setup_data()
        key_id, published = str(uuid4()), []
        async def cleanup():
            await asyncio.to_thread(files.discard_uncommitted, root, published)
        async def fail_after_publish(db):
            await files.save_bytes(db, root, key_id, 'file.txt', None, b'data', published=published)
            raise telegram.TelegramError(409, 'file_not_available')
        result = await roles.execute(self.sessions, key, key_id, 'fixture', {'x': 1}, fail_after_publish,
                                     success_status=201, on_rollback=cleanup)
        self.assertEqual(result, (409, {'code': 'file_not_available'}))
        self.assertEqual(list((root / 'telegram-notification-files').iterdir()), [])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_notification_files')), 0)
        class LostAcknowledgement:
            def __init__(self, factory):
                self.factory = factory
            def begin(self):
                inner = self.factory.begin()
                class Context:
                    async def __aenter__(self):
                        return await inner.__aenter__()
                    async def __aexit__(self, typ, value, tb):
                        result = await inner.__aexit__(typ, value, tb)
                        if typ is None:
                            raise OSError('synthetic lost commit acknowledgement')
                        return result
                return Context()
        key_id, published = str(uuid4()), []
        async def save(db):
            return await files.save_bytes(db, root, key_id, 'file.txt', None, b'data', published=published)
        with self.assertRaises(OSError):
            await roles.execute(LostAcknowledgement(self.sessions), key, key_id, 'fixture', {'x': 2}, save,
                                success_status=201, on_rollback=cleanup)
        self.assertEqual(len(published), 1)
        self.assertTrue((root / published[0]).exists())
        recovered = await files.get_file(self.sessions, root, command_key=key_id)
        self.assertEqual(recovered['file']['state'], 'available')

    async def test_registered_source_changed_after_copy_is_not_published(self):
        import platform_pg_telegram_incoming as incoming
        root, key, binding = await self.setup_data()
        path = root / 'registered.txt'
        path.write_bytes(b'original')
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE terms SET active=1 WHERE id=1'))
            await db.execute(text("""INSERT INTO documents(id,message_id,company_id,name,path,sha256,status)
                VALUES (1,1,1,'registered.txt','registered.txt',:hash,'unverified')"""),
                {'hash': hashlib.sha256(b'original').hexdigest()})
        body = {'document_id': 1, 'term_id': 1, 'offer_date': '2020-01-01', 'document_scope': 'offer'}
        key_id = str(uuid4())
        real_read = incoming._file_data
        count = 0
        def change_after_copy(*args, **kwargs):
            nonlocal count
            result = real_read(*args, **kwargs)
            count += 1
            if count == 1:
                path.write_bytes(b'changed')
            return result
        async def action(db):
            return await files.save_registered(db, root, key_id, body)
        with patch.object(incoming, '_file_data', side_effect=change_after_copy):
            result = await roles.execute(self.sessions, key, key_id, 'copy', body, action, success_status=201)
        self.assertEqual(result, (409, {'code': 'file_not_available'}))
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_notification_files')), 0)
        self.assertFalse((root / 'telegram-notification-files').exists())

    async def test_preview_aggregate_file_limit_and_missing_copy(self):
        root, key, binding = await self.setup_data()
        async def upload(data, name):
            key_id = str(uuid4())
            async def action(db):
                return await files.save_bytes(db, root, key_id, name, None, data)
            return (await roles.execute(self.sessions, key, key_id, 'fixture', {'name': name}, action, success_status=201))[1]['file']
        a = await upload(b'a' * files.MAX_FILE, 'a.bin')
        b = await upload(b'b' * files.MAX_FILE, 'b.bin')
        c = await upload(b'c', 'c.bin')
        payload = {'binding_ids': [binding], 'text': '', 'file_ids': [a['file_id'], b['file_id']],
                   'delivery_mode': 'separate', 'caption_file_id': None}
        result = await preview.preview(self.sessions, root, payload)
        self.assertEqual([part['file']['size_bytes'] for part in result['recipients'][0]['parts']], [files.MAX_FILE, files.MAX_FILE])
        with self.assertRaises(telegram.TelegramError) as error:
            await preview.preview(self.sessions, root, {**payload, 'file_ids': payload['file_ids'] + [c['file_id']]})
        self.assertEqual((error.exception.status, error.exception.code), (422, 'invalid_file'))
        async with self.sessions() as db:
            path = await db.scalar(text('SELECT path FROM telegram_notification_files WHERE file_id=CAST(:id AS uuid)'), {'id': a['file_id']})
        (root / path).unlink()
        self.assertEqual((await files.get_file(self.sessions, root, file_id=a['file_id']))['file']['state'], 'unavailable')
        with self.assertRaises(telegram.TelegramError) as error:
            await preview.preview(self.sessions, root, payload)
        self.assertEqual(error.exception.code, 'file_not_available')

    async def test_registered_source_changed_after_publication_rolls_back(self):
        root, key, binding = await self.setup_data()
        path = root / 'registered.txt'
        path.write_bytes(b'original')
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE terms SET active=1 WHERE id=1'))
            await db.execute(text("""INSERT INTO documents(id,message_id,company_id,name,path,sha256,status)
                VALUES (1,1,1,'registered.txt','registered.txt',:hash,'unverified')"""),
                {'hash': hashlib.sha256(b'original').hexdigest()})
        body = {'document_id': 1, 'term_id': 1, 'offer_date': '2020-01-01', 'document_scope': 'offer'}
        key_id = str(uuid4())
        original_publish = files._publish
        def publish_then_change(*args, **kwargs):
            result = original_publish(*args, **kwargs)
            path.write_bytes(b'changed')
            return result
        async def action(db):
            return await files.save_registered(db, root, key_id, body)
        with patch.object(files, '_publish', side_effect=publish_then_change):
            result = await roles.execute(self.sessions, key, key_id, 'copy', body, action, success_status=201)
        self.assertEqual(result, (409, {'code': 'file_not_available'}))
        self.assertEqual(list((root / 'telegram-notification-files').iterdir()), [])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_notification_files')), 0)

    async def test_publish_compensates_failures_after_link(self):
        import os
        import stat
        root, key, binding = await self.setup_data()
        real_fsync = os.fsync
        root_inode = root.stat().st_ino
        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode) and os.fstat(fd).st_ino != root_inode:
                raise OSError('synthetic fsync failure')
            return real_fsync(fd)
        with patch.object(files.os, 'fsync', side_effect=fail_directory):
            with self.assertRaises(telegram.TelegramError):
                files._publish(root, str(uuid4()), b'data')
        self.assertEqual(list((root / 'telegram-notification-files').iterdir()), [])
        real_unlink = os.unlink
        failed = False
        def fail_first_temp(path, *args, **kwargs):
            nonlocal failed
            if isinstance(path, str) and path.startswith('.pending-') and not failed:
                failed = True
                raise OSError('synthetic unlink failure')
            return real_unlink(path, *args, **kwargs)
        with patch.object(files.os, 'unlink', side_effect=fail_first_temp):
            with self.assertRaises(telegram.TelegramError):
                files._publish(root, str(uuid4()), b'data')
        self.assertEqual(list((root / 'telegram-notification-files').iterdir()), [])

    async def test_upload_validation_and_storage_failures_are_sanitized(self):
        from fastapi import FastAPI, Request
        from httpx import ASGITransport, AsyncClient
        import fastapi_pg_telegram as api
        root, key, binding = await self.setup_data()
        async def access(request: Request):
            request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access, root))
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            path = api.PREFIX + '/message-files'
            body = {'name': 'file.txt', 'mime_type': None, 'content_base64': 'YQ=='}
            headers = {'idempotency-key': str(uuid4())}
            with patch.object(telegram, 'load_key', return_value=key):
                for change in ({'name': '../escape'}, {'name': ''}, {'name': 'bad\x00name'},
                               {'mime_type': 'bad\nheader'}, {'content_base64': 'YR=='}, {'content_base64': ''},
                               {'content_base64': '!!!!'}):
                    response = await client.post(path, json={**body, **change}, headers=headers)
                    self.assertEqual(response.status_code, 422)
                    self.assertNotIn('content_base64', response.text)
                invalid_key = await client.post(path, json=body, headers={'idempotency-key': 'invalid'})
                self.assertEqual(invalid_key.status_code, 422)
                outside = Path(tempfile.mkdtemp())
                self.addCleanup(lambda: outside.rmdir())
                (root / 'telegram-notification-files').symlink_to(outside, target_is_directory=True)
                unsafe = await client.post(path, json=body, headers=headers)
                self.assertEqual((unsafe.status_code, unsafe.json()['code']), (503, 'storage_unavailable'))
                self.assertEqual(list(outside.iterdir()), [])
                self.assertNotIn(str(root), unsafe.text)

    async def test_preview_missing_files_empty_content_and_untrusted_provenance(self):
        root, key, binding = await self.setup_data()
        payload = {'binding_ids': [binding], 'text': '', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None}
        with self.assertRaises(telegram.TelegramError) as error:
            await preview.preview(self.sessions, root, payload)
        self.assertEqual(error.exception.code, 'empty_message')
        missing = str(uuid4())
        with self.assertRaises(telegram.TelegramError) as error:
            await preview.preview(self.sessions, root, {**payload, 'file_ids': [missing]})
        self.assertEqual(error.exception.code, 'file_not_available')
        with self.assertRaises(telegram.TelegramError) as error:
            await files.get_file(self.sessions, root, file_id=missing)
        self.assertEqual(error.exception.code, 'not_found')
        with self.assertRaises(telegram.TelegramError) as error:
            await files.get_file(self.sessions, root, file_id='invalid')
        self.assertEqual(error.exception.code, 'invalid_request')
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_bindings SET provenance='{}' WHERE binding_id=CAST(:id AS uuid)"), {'id': binding})
        result = await preview.preview(self.sessions, root, {**payload, 'text': 'hello'})
        self.assertEqual(result['recipients'], [])
        self.assertEqual(result['excluded'], [{'binding_id': binding, 'reason_code': 'binding_conflict'}])

    async def test_storage_failure_and_oversized_registered_document(self):
        import platform_pg_telegram_archive as archive
        import platform_pg_telegram_incoming as incoming
        root, key, binding = await self.setup_data()
        with self.assertRaises(telegram.TelegramError) as error:
            files._publish(None, str(uuid4()), b'data')
        self.assertEqual(error.exception.code, 'storage_unavailable')
        directory = root / 'telegram-notification-files'
        directory.mkdir(mode=0o755)
        directory.chmod(0o755)
        with self.assertRaises(telegram.TelegramError) as error:
            files._publish(root, str(uuid4()), b'data')
        self.assertEqual(error.exception.code, 'storage_unavailable')
        directory.chmod(0o700)
        original = root / 'registered.txt'
        original.write_bytes(b'x' * (files.MAX_FILE + 1))
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE terms SET active=1 WHERE id=1'))
            await db.execute(text("""INSERT INTO documents(id,message_id,company_id,name,path,sha256,status)
                VALUES (1,1,1,'registered.txt','registered.txt',:hash,'unverified')"""),
                {'hash': hashlib.sha256(original.read_bytes()).hexdigest()})
        body = {'document_id': 1, 'term_id': 1, 'offer_date': '2020-01-01', 'document_scope': 'company'}
        async def run():
            command_key = str(uuid4())
            async def action(db):
                return await files.save_registered(db, root, command_key, body)
            return await roles.execute(self.sessions, key, command_key, 'copy', body, action, success_status=201)
        self.assertEqual(await run(), (413, {'code': 'file_too_large'}))
        with original.open('wb') as stream:
            stream.truncate(20 * 1024 * 1024 + 1)
        self.assertEqual(await run(), (413, {'code': 'file_too_large'}))
        original.write_bytes(b'ok')
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE documents SET sha256=:hash WHERE id=1'), {'hash': hashlib.sha256(b'ok').hexdigest()})
        with patch.object(incoming, '_file_data', side_effect=archive.ArchiveError('I/O')):
            self.assertEqual(await run(), (503, {'code': 'storage_unavailable'}))
        self.assertEqual(list(directory.iterdir()), [])
        for change in ({'term_id': True}, {'document_id': 0}, {'offer_date': '2026-02-30'},
                       {'document_scope': 'other'}, {'document_id': 2**53}):
            self.assertFalse(files.valid_registered({**body, **change}))

    async def test_concurrent_upload_replay_and_by_key_before_commit(self):
        import asyncio
        root, key, binding = await self.setup_data()
        key_id = str(uuid4())
        body = {'name': 'file.txt', 'mime_type': None, 'content_base64': 'ZGF0YQ=='}
        entered, release = asyncio.Event(), asyncio.Event()
        async def action(db):
            result = await files.save_bytes(db, root, key_id, 'file.txt', None, b'data')
            entered.set()
            await release.wait()
            return result
        first = asyncio.create_task(roles.execute(self.sessions, key, key_id, 'POST:upload', body, action, success_status=201))
        await entered.wait()
        with self.assertRaises(telegram.TelegramError) as error:
            await files.get_file(self.sessions, root, command_key=key_id)
        self.assertEqual(error.exception.code, 'not_found')
        async def forbidden(db):
            self.fail('idempotent concurrent replay must not publish twice')
        second = asyncio.create_task(roles.execute(self.sessions, key, key_id, 'POST:upload', body, forbidden, success_status=201))
        await asyncio.sleep(0.05)
        self.assertFalse(second.done())
        release.set()
        a, b = await asyncio.gather(first, second)
        self.assertEqual(a, b)
        self.assertEqual(len(list((root / 'telegram-notification-files').iterdir())), 1)
        self.assertEqual((await files.get_file(self.sessions, root, command_key=key_id))['file'], a[1]['file'])

    async def test_published_copy_is_verified_before_database_registration(self):
        import os
        root, key, binding = await self.setup_data()
        real_link = os.link
        def corrupt_after_link(src, dst, *args, **kwargs):
            real_link(src, dst, *args, **kwargs)
            fd = os.open(dst, os.O_WRONLY | os.O_TRUNC, dir_fd=kwargs['dst_dir_fd'])
            try:
                os.write(fd, b'corrupt')
            finally:
                os.close(fd)
        with patch.object(files.os, 'link', side_effect=corrupt_after_link):
            with self.assertRaises(telegram.TelegramError) as error:
                files._publish(root, str(uuid4()), b'original')
        self.assertEqual(error.exception.code, 'storage_unavailable')
        self.assertEqual(list((root / 'telegram-notification-files').iterdir()), [])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_notification_files')), 0)

    async def test_root_fsync_retry_and_compensating_sync(self):
        import os
        import stat
        root, key, binding = await self.setup_data()
        real_fsync = os.fsync
        root_inode = root.stat().st_ino
        def fail_root(fd):
            if os.fstat(fd).st_ino == root_inode:
                raise OSError('root sync failed')
            return real_fsync(fd)
        with patch.object(files.os, 'fsync', side_effect=fail_root):
            with self.assertRaises(telegram.TelegramError) as error:
                files._publish(root, str(uuid4()), b'data')
        self.assertEqual(str(error.exception.__cause__), 'root sync failed')
        directory = root / 'telegram-notification-files'
        self.assertTrue(directory.is_dir())
        self.assertEqual(list(directory.iterdir()), [])
        syncs = []
        def track(fd):
            info = os.fstat(fd)
            syncs.append(('directory' if stat.S_ISDIR(info.st_mode) else 'file', info.st_ino))
            return real_fsync(fd)
        with patch.object(files.os, 'fsync', side_effect=track):
            result = files._publish(root, str(uuid4()), b'data')
        self.assertEqual([kind for kind, _ in syncs], ['directory', 'file', 'directory'])
        self.assertEqual(syncs[0][1], root_inode)
        self.assertEqual(syncs[-1][1], directory.stat().st_ino)
        (root / result).unlink()
        child_calls = 0
        def fail_first_child(fd):
            nonlocal child_calls
            info = os.fstat(fd)
            if stat.S_ISDIR(info.st_mode) and info.st_ino != root_inode:
                child_calls += 1
                if child_calls == 1:
                    raise OSError('initial directory sync failed')
            return real_fsync(fd)
        with patch.object(files.os, 'fsync', side_effect=fail_first_child):
            with self.assertRaises(telegram.TelegramError) as error:
                files._publish(root, str(uuid4()), b'data')
        self.assertEqual(str(error.exception.__cause__), 'initial directory sync failed')
        self.assertEqual(child_calls, 2)
        self.assertEqual(list(directory.iterdir()), [])

    async def test_compensation_failure_preserves_original_uncertainty(self):
        import os
        import stat
        root, key, binding = await self.setup_data()
        real_fsync, real_unlink = os.fsync, os.unlink
        root_inode = root.stat().st_ino
        def failing_sync(fd):
            info = os.fstat(fd)
            if stat.S_ISDIR(info.st_mode) and info.st_ino != root_inode:
                raise OSError('original publish sync failure')
            return real_fsync(fd)
        def failing_removal(path, *args, **kwargs):
            if isinstance(path, str) and len(path) == 32:
                raise OSError('compensation failure')
            return real_unlink(path, *args, **kwargs)
        with patch.object(files.os, 'fsync', side_effect=failing_sync), patch.object(files.os, 'unlink', side_effect=failing_removal):
            with self.assertRaises(telegram.TelegramError) as error:
                files._publish(root, str(uuid4()), b'data')
        self.assertEqual(error.exception.code, 'storage_unavailable')
        self.assertEqual(str(error.exception.__cause__), 'original publish sync failure')
        self.assertEqual(len(list((root / 'telegram-notification-files').iterdir())), 1)
        async def failing_action(db):
            raise ValueError('original transaction failure')
        async def failed_cleanup():
            raise OSError('cleanup failure')
        with self.assertRaisesRegex(ValueError, 'original transaction failure'):
            await roles.execute(self.sessions, key, str(uuid4()), 'fixture', {'x': 1}, failing_action, on_rollback=failed_cleanup)

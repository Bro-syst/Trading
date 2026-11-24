"""Synthetic PostgreSQL tests for durable Telegram operations; no network."""
import asyncio
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text
from starlette.datastructures import QueryParams

import platform_pg_telegram as telegram
import platform_pg_telegram_operations as operations
import platform_pg_telegram_preview as preview
import platform_pg_telegram_roles as roles
import test_telegram_stage3_roles as previous
import test_telegram_stage6_preview as stage6


@unittest.skipUnless(previous.URL.endswith('/telegram_stage1_synthetic_20261123'), 'requires explicitly named isolated database')
class StageSeven(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = previous.StageThree.asyncSetUp
    asyncTearDown = previous.StageThree.asyncTearDown
    setup_data = stage6.StageSix.setup_data

    async def test_server_failure_is_ambiguous(self):
        import platform_pg_telegram_worker as worker
        response = {'trusted': True, 'body': {'ok': False, 'error_code': 500}}
        self.assertEqual(worker.classify(response), {'state': 'unknown', 'reason_code': 'network_ambiguous'})

    async def test_send_replay_snapshot_staleness_and_no_network(self):
        root, key, binding = await self.setup_data()
        data = {'binding_ids': [binding], 'text': 'hello', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None}
        saved = await preview.preview(self.sessions, root, data)
        payload = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}
        command_key = str(uuid4())
        async def action(db):
            return await operations.create(db, root, command_key, payload)
        result = await roles.execute(self.sessions, key, command_key, 'POST:send', payload, action, success_status=202)
        self.assertEqual(result[0], 202)
        self.assertEqual(await roles.execute(self.sessions, key, command_key, 'POST:send', payload, action, success_status=202), result)
        detail = (await operations.get(self.sessions, command_key=command_key))['operation']
        self.assertEqual(detail['recipients'][0]['parts'][0]['text'], 'hello')
        self.assertEqual(detail['status'], 'pending')
        self.assertEqual((await operations.list_operations(self.sessions, QueryParams()))['items'][0]['operation_id'], result[1]['operation_id'])
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE chats SET recipient=0 WHERE id=2'))
        fresh_key = str(uuid4())
        async def stale(db):
            return await operations.create(db, root, fresh_key, payload)
        self.assertEqual(await roles.execute(self.sessions, key, fresh_key, 'POST:send', payload, stale, success_status=202),
                         (409, {'code': 'snapshot_stale'}))
        self.assertEqual(await roles.execute(self.sessions, key, command_key, 'POST:send', payload, action, success_status=202), result)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_operations')), 1)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_delivery_queue')), 1)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM sends')), 0)
            self.assertEqual(await db.scalar(text('SELECT state FROM telegram_delivery_control')), 'ready')

    async def test_concurrent_same_key_one_operation(self):
        root, key, binding = await self.setup_data()
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [],
                'delivery_mode': 'separate', 'caption_file_id': None})
        payload = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}
        command_key = str(uuid4())
        entered, release = asyncio.Event(), asyncio.Event()
        async def first_action(db):
            result = await operations.create(db, root, command_key, payload)
            entered.set()
            await release.wait()
            return result
        async def forbidden(db):
            self.fail('idempotent replay cannot create another operation')
        first = asyncio.create_task(roles.execute(self.sessions, key, command_key, 'POST:send', payload, first_action, success_status=202))
        await entered.wait()
        second = asyncio.create_task(roles.execute(self.sessions, key, command_key, 'POST:send', payload, forbidden, success_status=202))
        await asyncio.sleep(.05)
        self.assertFalse(second.done())
        release.set()
        a, b = await asyncio.gather(first, second)
        self.assertEqual(a, b)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_operations')), 1)

    async def test_worker_fake_accept_and_unknown_without_real_network(self):
        import platform_pg_telegram_worker as worker
        root, key, binding = await self.setup_data()
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [],
            'delivery_mode': 'separate', 'caption_file_id': None})
        body, key_id = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def action(db):
            return await operations.create(db, root, key_id, body)
        result = await roles.execute(self.sessions, key, key_id, 'POST:send', body, action, success_status=202)
        class Fake:
            calls = []
            async def check(self, token, chat):
                return True
            async def send(self, token, chat, part, attachment):
                self.calls.append((chat, part['text']))
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 100}}}
        transport = Fake()
        executor = worker.Worker(self.engine, root, transport)
        self.assertTrue(await executor.start())
        self.assertTrue(await executor.run_once())
        self.assertEqual(transport.calls, [('-55', 'hello')])
        operation = (await operations.get(self.sessions, operation_id=result[1]['operation_id']))['operation']
        self.assertEqual(operation['status'], 'completed')
        self.assertEqual(operation['recipients'][0]['parts'][0]['attempts'][0]['telegram_message_id'], '100')
        await executor.stop()
        self.assertEqual(worker.classify({'trusted': True, 'body': {'ok': True, 'result': {'message_id': 0}}})['state'], 'unknown')
        self.assertEqual(worker.classify({'trusted': False, 'body': {'ok': False, 'error_code': 400}})['state'], 'unknown')

    async def test_lock_loss_quarantines_until_explicit_stop_and_sends_unknown(self):
        import platform_pg_telegram_worker as worker
        root, key, binding = await self.setup_data()
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [],
            'delivery_mode': 'separate', 'caption_file_id': None})
        body, key_id = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def action(db):
            return await operations.create(db, root, key_id, body)
        created = await roles.execute(self.sessions, key, key_id, 'POST:send', body, action, success_status=202)
        entered, release = asyncio.Event(), asyncio.Event()
        class Fake:
            calls = 0
            async def check(self, token, chat):
                return True
            async def send(self, token, chat, part, attachment):
                self.calls += 1
                entered.set()
                await release.wait()
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 1}}}
        fake = Fake()
        first = worker.Worker(self.engine, root, fake)
        self.assertTrue(await first.start())
        live_status = await telegram.status(self.sessions, False)
        self.assertEqual(live_status['quarantine']['delivery']['state'], 'clear')
        task = asyncio.create_task(first.run_once())
        await asyncio.wait_for(entered.wait(), 5)
        with self.assertRaises(telegram.TelegramError):
            await first.stop()
        await first.connection.invalidate()
        second = worker.Worker(self.engine, root, fake)
        self.assertFalse(await second.start())
        guard = await telegram.status(self.sessions, False)
        self.assertEqual(guard['quarantine']['delivery']['state'], 'restricted')
        self.assertEqual(fake.calls, 1)
        release.set()
        with self.assertRaises(Exception):
            await task
        with self.assertRaises(telegram.TelegramError):
            await worker.attest_stopped(self.engine, actor_id='operator', reason='no proof', stopped=False)
        self.assertTrue(await worker.attest_stopped(self.engine, actor_id='operator', reason='fake process stopped', stopped=True))
        operation = (await operations.get(self.sessions, operation_id=created[1]['operation_id']))['operation']
        self.assertEqual(operation['status'], 'unknown')
        self.assertEqual(operation['recipients'][0]['parts'][0]['attempts'][0]['reason_code'], 'worker_interrupted')
        self.assertEqual(operation['recipients'][0]['parts'][0]['late_observations'][0]['result'], 'accepted')
        self.assertTrue(await second.start())
        self.assertFalse(await second.run_once())
        self.assertEqual(fake.calls, 1)
        await second.stop()

    async def test_unknown_decision_retry_and_late_conflict(self):
        import platform_pg_telegram_worker as worker
        root, key, binding = await self.setup_data()
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [],
            'delivery_mode': 'separate', 'caption_file_id': None})
        body, key_id = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def action(db):
            return await operations.create(db, root, key_id, body)
        result = await roles.execute(self.sessions, key, key_id, 'POST:send', body, action, success_status=202)
        class Fake:
            async def check(self, token, chat):
                return True
            async def send(self, token, chat, part, attachment):
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 0}}}
        runner = worker.Worker(self.engine, root, Fake())
        self.assertTrue(await runner.start())
        self.assertTrue(await runner.run_once())
        op_id = result[1]['operation_id']
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        part = op['recipients'][0]['parts'][0]
        self.assertEqual(op['status'], 'unknown')
        self.assertTrue(part['attempts'][0]['telegram_message_id_zero'])
        payload = {'action': 'confirm_rejected', 'part_id': part['part_id'], 'binding_id': None,
                   'attempt_id': part['attempts'][0]['attempt_id'], 'resolution': None, 'observation_ids': [],
                   'reason': 'fake reconciliation', 'expected_revision': op['revision']}
        async def decide(body):
            async def mutate(db):
                return await operations.resolve(db, root, op_id, body, 'employee')
            return await roles.execute(self.sessions, key, str(uuid4()), 'POST:resolve', body, mutate)
        status, out = await decide(payload)
        self.assertEqual(status, 200)
        self.assertEqual(out['operation']['status'], 'rejected')
        self.assertEqual(await decide(payload), (409, {'code': 'revision_conflict'}))
        retry = {**payload, 'action': 'retry_rejected', 'attempt_id': None, 'expected_revision': out['operation']['revision']}
        status, out = await decide(retry)
        self.assertEqual(status, 200)
        part = out['operation']['recipients'][0]['parts'][0]
        self.assertEqual(len(part['attempts']), 2)
        late = await worker.observe_late(self.sessions, payload['attempt_id'], 'accepted', '123')
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        part = op['recipients'][0]['parts'][0]
        self.assertEqual(op['status'], 'unknown')
        self.assertTrue(part['late_conflict'])
        resolution = {**payload, 'action': 'resolve_late_conflict', 'resolution': 'confirm_sent',
                      'observation_ids': [late['observation_id']], 'expected_revision': op['revision']}
        status, out = await decide(resolution)
        self.assertEqual(status, 200)
        self.assertEqual(out['operation']['status'], 'completed')
        part = out['operation']['recipients'][0]['parts'][0]
        self.assertTrue(part['attempts'][1]['cancelled'])
        await runner.stop()

    async def test_trusted_429_waits_and_other_chat_continues(self):
        import datetime as dt
        import json
        import platform_pg_telegram_worker as worker
        root, key, first_binding = await self.setup_data()
        second_binding, ns = str(uuid4()), str(uuid4())
        provenance = {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
                      'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE chats SET recipient=1 WHERE id=3'))
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,
                internal_chat_id,linked_at,telegram_title,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-66','42','active',3,now(),'Other','group',CAST(:p AS jsonb))"""),
                {'id': second_binding, 'ns': ns, 'p': json.dumps(provenance)})
        saved = await preview.preview(self.sessions, root, {'binding_ids': [first_binding, second_binding], 'text': 'hello',
            'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None})
        body, key_id = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def action(db):
            return await operations.create(db, root, key_id, body)
        result = await roles.execute(self.sessions, key, key_id, 'POST:send', body, action, success_status=202)
        class Fake:
            calls = []
            async def check(self, token, chat):
                return True
            async def send(self, token, chat, part, attachment):
                self.calls.append(chat)
                if chat == '-66' and self.calls.count(chat) == 1:
                    return {'trusted': True, 'body': {'ok': False, 'error_code': 429, 'parameters': {'retry_after': 1}}}
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 44}}}
        fake = Fake()
        runner = worker.Worker(self.engine, root, fake)
        self.assertTrue(await runner.start())
        self.assertTrue(await runner.run_once())
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
        self.assertTrue(await runner.run_once())
        self.assertEqual(fake.calls, ['-66', '-55'])
        op = (await operations.get(self.sessions, operation_id=result[1]['operation_id']))['operation']
        self.assertEqual(op['status'], 'partial')
        first = next(r for r in op['recipients'] if r['binding_id'] == second_binding)
        self.assertEqual(first['parts'][0]['attempts'][0]['retry_after_seconds'], 1)
        async with self.sessions.begin() as db:
            first['parts'][0]['attempts'][0]['next_attempt_at'] = (dt.datetime.now(dt.timezone.utc)-dt.timedelta(seconds=1)).isoformat()
            await db.execute(text("UPDATE telegram_operations SET snapshot=CAST(:snapshot AS jsonb) WHERE operation_id=CAST(:id AS uuid)"), {'snapshot': json.dumps(op), 'id': result[1]['operation_id']})
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
            await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
        self.assertTrue(await runner.run_once())
        self.assertEqual(fake.calls, ['-66', '-55', '-66'])
        self.assertEqual((await operations.get(self.sessions, operation_id=result[1]['operation_id']))['operation']['status'], 'completed')
        await runner.stop()

    async def test_loopback_bot_api_text_file_partial_and_explicit_retry(self):
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import platform_pg_telegram_files as files
        import platform_pg_telegram_transport as transport_module
        import platform_pg_telegram_worker as worker
        root, key, binding = await self.setup_data()
        upload_key = str(uuid4())
        async def upload(db):
            return await files.save_bytes(db, root, upload_key, 'fake.txt', 'text/plain', b'fake attachment')
        file = (await roles.execute(self.sessions, key, upload_key, 'fixture', {'name': 'fake'}, upload, success_status=201))[1]['file']
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [file['file_id']],
            'delivery_mode': 'separate', 'caption_file_id': None})
        body, key_id = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def action(db):
            return await operations.create(db, root, key_id, body)
        result = await roles.execute(self.sessions, key, key_id, 'POST:send', body, action, success_status=202)
        calls = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                data = self.rfile.read(int(self.headers['Content-Length']))
                method = self.path.rsplit('/', 1)[-1]
                calls.append((method, data))
                if method == 'getChat':
                    answer, status = {'ok': True, 'result': {'id': -55, 'type': 'group'}}, 200
                elif method == 'sendDocument' and sum(name == 'sendDocument' for name, _ in calls) == 1:
                    answer, status = {'ok': False, 'error_code': 400}, 400
                else:
                    answer, status = {'ok': True, 'result': {'message_id': 123}}, 200
                encoded = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with patch.dict('os.environ', {'TRADING_TELEGRAM_CLOSED_TEST': '1',
                                     'TRADING_TELEGRAM_FAKE_API_BASE': f'http://127.0.0.1:{server.server_port}'}):
            runner = worker.Worker(self.engine, root, transport_module.BotAPI())
            self.assertTrue(await runner.start())
            self.assertTrue(await runner.run_once())
            async with self.sessions.begin() as db:
                await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
                await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
            self.assertTrue(await runner.run_once())
            op = (await operations.get(self.sessions, operation_id=result[1]['operation_id']))['operation']
            self.assertEqual(op['status'], 'partial')
            text_part, file_part = op['recipients'][0]['parts']
            self.assertEqual((text_part['status'], file_part['status']), ('accepted', 'rejected'))
            self.assertIn(b'fake attachment', next(raw for name, raw in calls if name == 'sendDocument'))
            resolve = {'action': 'retry_rejected', 'part_id': file_part['part_id'], 'binding_id': None,
                       'attempt_id': None, 'resolution': None, 'observation_ids': [], 'reason': 'fake evidence',
                       'expected_revision': op['revision']}
            async def mutate(db):
                return await operations.resolve(db, root, result[1]['operation_id'], resolve, 'employee')
            changed = await roles.execute(self.sessions, key, str(uuid4()), 'POST:resolve', resolve, mutate)
            self.assertEqual(changed[0], 200)
            async with self.sessions.begin() as db:
                await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
                await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
            self.assertTrue(await runner.run_once())
            op = (await operations.get(self.sessions, operation_id=result[1]['operation_id']))['operation']
            self.assertEqual(op['status'], 'completed')
            self.assertEqual([name for name, _ in calls].count('sendMessage'), 1)
            self.assertEqual([name for name, _ in calls].count('sendDocument'), 2)
            await runner.stop()

    async def test_missing_file_blocks_before_first_and_after_accepted_text(self):
        import platform_pg_telegram_files as files
        import platform_pg_telegram_worker as worker
        root, key, binding = await self.setup_data()
        file_key = str(uuid4())
        async def upload(db):
            return await files.save_bytes(db, root, file_key, 'file.txt', 'text/plain', b'data')
        file = (await roles.execute(self.sessions, key, file_key, 'fixture', {}, upload, success_status=201))[1]['file']
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [file['file_id']],
            'delivery_mode': 'separate', 'caption_file_id': None})
        body, key_id = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def action(db):
            return await operations.create(db, root, key_id, body)
        result = await roles.execute(self.sessions, key, key_id, 'POST:send', body, action, success_status=202)
        async with self.sessions() as db:
            path = await db.scalar(text('SELECT path FROM telegram_notification_files WHERE file_id=CAST(:id AS uuid)'), {'id': file['file_id']})
        target = root / path
        target.unlink()
        class Fake:
            calls = []
            async def check(self, token, chat):
                return True
            async def send(self, token, chat, part, attachment):
                self.calls.append(part['kind'])
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 1}}}
        fake = Fake()
        runner = worker.Worker(self.engine, root, fake)
        self.assertTrue(await runner.start())
        self.assertFalse(await runner.run_once())
        self.assertEqual(fake.calls, [])
        operation = (await operations.get(self.sessions, operation_id=result[1]['operation_id']))['operation']
        self.assertEqual(operation['recipients'][0]['parts'][0]['pause_reason'], 'file_unavailable')
        target.write_bytes(b'data')
        for _ in range(3):
            self.assertFalse(await runner.run_once())
        self.assertEqual(fake.calls, [])
        cancel = {'action': 'cancel_remaining', 'part_id': None, 'binding_id': None, 'attempt_id': None,
                  'resolution': None, 'observation_ids': [], 'reason': 'reviewed', 'expected_revision': operation['revision']}
        async def resolve(db): return await operations.resolve(db, root, result[1]['operation_id'], cancel, 'employee')
        self.assertEqual((await roles.execute(self.sessions, key, str(uuid4()), 'POST:resolve', cancel, resolve))[0], 200)
        key_id = str(uuid4())
        result = await roles.execute(self.sessions, key, key_id, 'POST:send', body, action, success_status=202)
        self.assertTrue(await runner.run_once())
        self.assertEqual(fake.calls, ['text'])
        target.unlink()
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
            await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
        self.assertFalse(await runner.run_once())
        self.assertEqual(fake.calls, ['text'])
        operation = (await operations.get(self.sessions, operation_id=result[1]['operation_id']))['operation']
        self.assertEqual(operation['status'], 'partial')
        text_part, file_part = operation['recipients'][0]['parts']
        self.assertEqual(text_part['status'], 'accepted')
        self.assertEqual(file_part['pause_reason'], 'file_unavailable')
        cancel = {**cancel, 'expected_revision': operation['revision']}
        self.assertEqual((await roles.execute(self.sessions, key, str(uuid4()), 'POST:resolve', cancel, resolve))[0], 200)
        operation = (await operations.get(self.sessions, operation_id=result[1]['operation_id']))['operation']
        self.assertEqual(operation['status'], 'partial')
        saved2 = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'next', 'file_ids': [],
            'delivery_mode': 'separate', 'caption_file_id': None})
        body = {'preview_id': saved2['preview_id'], 'expected_revision': saved2['revision']}
        key_id = str(uuid4())
        next_result = await roles.execute(self.sessions, key, key_id, 'POST:send', body, action, success_status=202)
        self.assertTrue(await runner.run_once())
        self.assertEqual((await operations.get(self.sessions, operation_id=next_result[1]['operation_id']))['operation']['status'], 'completed')
        await runner.stop()

    async def test_confirmed_chat_migration_shares_queue_barrier(self):
        import json
        import platform_pg_telegram_worker as worker
        root, key, old_binding = await self.setup_data()
        new_binding, ns = str(uuid4()), str(uuid4())
        provenance = {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
                      'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE chats SET recipient=1 WHERE id=3'))
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,
                internal_chat_id,linked_at,telegram_title,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-66','42','active',3,now(),'New','group',CAST(:p AS jsonb))"""),
                {'id': new_binding, 'ns': ns, 'p': json.dumps(provenance)})
        async def enqueue(binding):
            saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [],
                'delivery_mode': 'separate', 'caption_file_id': None})
            body, key_id = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
            async def action(db):
                return await operations.create(db, root, key_id, body)
            return (await roles.execute(self.sessions, key, key_id, 'POST:send', body, action, success_status=202))[1]['operation_id']
        old_id, new_id = await enqueue(old_binding), await enqueue(new_binding)
        class Fake:
            calls = []
            async def check(self, token, chat):
                return True
            async def send(self, token, chat, part, attachment):
                self.calls.append(chat)
                if chat == '-55':
                    return {'trusted': True, 'body': {'ok': False, 'error_code': 400, 'parameters': {'migrate_to_chat_id': -66}}}
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 4}}}
        fake = Fake()
        runner = worker.Worker(self.engine, root, fake)
        self.assertTrue(await runner.start())
        self.assertTrue(await runner.run_once())
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
            await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_delivery_chat_migrations')), 1)
        self.assertFalse(await runner.run_once())
        self.assertEqual(fake.calls, ['-55'])
        old = (await operations.get(self.sessions, operation_id=old_id))['operation']
        self.assertEqual(old['recipients'][0]['parts'][0]['pause_reason'], 'chat_migrated')
        cancel = {'action': 'cancel_remaining', 'part_id': None, 'binding_id': None, 'resolution': None,
                  'attempt_id': None, 'observation_ids': [], 'reason': 'manual reconciliation', 'expected_revision': old['revision']}
        async def resolve(db):
            return await operations.resolve(db, root, old_id, cancel, 'employee')
        self.assertEqual((await roles.execute(self.sessions, key, str(uuid4()), 'POST:resolve', cancel, resolve))[0], 200)
        self.assertTrue(await runner.run_once())
        self.assertEqual(fake.calls, ['-55', '-66'])
        self.assertEqual((await operations.get(self.sessions, operation_id=new_id))['operation']['status'], 'completed')
        await runner.stop()

    async def test_migration_detects_already_in_flight_other_address(self):
        import json
        import platform_pg_telegram_worker as worker
        root, key, old_binding = await self.setup_data()
        new_binding, ns = str(uuid4()), str(uuid4())
        provenance = {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
                      'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE chats SET recipient=1 WHERE id=3'))
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,
                internal_chat_id,linked_at,telegram_title,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-66','42','active',3,now(),'New','group',CAST(:p AS jsonb))"""),
                {'id': new_binding, 'ns': ns, 'p': json.dumps(provenance)})
        async def enqueue(binding):
            saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [],
                'delivery_mode': 'separate', 'caption_file_id': None})
            body, key_id = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
            async def action(db):
                return await operations.create(db, root, key_id, body)
            return (await roles.execute(self.sessions, key, key_id, 'POST:send', body, action, success_status=202))[1]['operation_id']
        old_id, new_id = await enqueue(old_binding), await enqueue(new_binding)
        new_op = (await operations.get(self.sessions, operation_id=new_id))['operation']
        new_op['recipients'][0]['parts'][0]['attempts'][0]['state'] = 'in_flight'
        operations._aggregate(new_op)
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE telegram_operations SET snapshot=CAST(:data AS jsonb) WHERE operation_id=CAST(:id AS uuid)'),
                             {'id': new_id, 'data': json.dumps(new_op)})
        class Fake:
            calls = []
            async def check(self, token, chat): return True
            async def send(self, token, chat, part, attachment):
                self.calls.append(chat)
                return {'trusted': True, 'body': {'ok': False, 'error_code': 400, 'parameters': {'migrate_to_chat_id': -66}}}
        fake = Fake()
        runner = worker.Worker(self.engine, root, fake)
        self.assertTrue(await runner.start())
        self.assertTrue(await runner.run_once())
        old = (await operations.get(self.sessions, operation_id=old_id))['operation']
        new = (await operations.get(self.sessions, operation_id=new_id))['operation']
        self.assertEqual(old['recipients'][0]['parts'][0]['pause_reason'], 'chat_migrated')
        self.assertEqual(new['recipients'][0]['parts'][0]['pause_reason'], 'chat_migrated')
        self.assertEqual(new['recipients'][0]['parts'][0]['attempts'][0]['state'], 'in_flight')
        async with self.sessions() as db:
            self.assertTrue(await db.scalar(text('SELECT conflict FROM telegram_delivery_chat_migrations')))
        self.assertFalse(await runner.run_once())
        self.assertEqual(fake.calls, ['-55'])
        await runner.connection.invalidate()
        await runner.connection.close()
        runner.connection = None
        runner.active = False

    async def test_http_send_history_and_cancel_idempotency(self):
        from fastapi import FastAPI, HTTPException, Request
        from httpx import ASGITransport, AsyncClient
        import fastapi_pg_telegram as api
        root, key, binding = await self.setup_data()
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [],
            'delivery_mode': 'separate', 'caption_file_id': None})
        async def access(request: Request):
            if request.headers.get('x-user') != 'yes':
                raise HTTPException(401)
            if request.method == 'POST' and (request.headers.get('origin') != 'http://local' or request.headers.get('x-csrf-token') != 'ok'):
                raise HTTPException(403)
            request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access, root))
        key_id = str(uuid4())
        headers = {'x-user': 'yes', 'origin': 'http://local', 'x-csrf-token': 'ok', 'idempotency-key': key_id}
        body = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            path = api.PREFIX + '/messages/send'
            self.assertEqual((await client.post(path, json=body)).status_code, 401)
            self.assertEqual((await client.post(path, json=body, headers={**headers, 'origin': 'http://evil'})).status_code, 403)
            with patch.object(telegram, 'load_key', return_value=key):
                created = await client.post(path, json=body, headers=headers)
                self.assertEqual(created.status_code, 202, created.text)
                self.assertEqual((await client.post(path, json=body, headers=headers)).json(), created.json())
                changed = await client.post(path, json={**body, 'expected_revision': 'other'}, headers=headers)
                self.assertEqual((changed.status_code, changed.json()['code']), (409, 'idempotency_conflict'))
                found = await client.get(api.PREFIX + '/operations/by-key/' + key_id, headers=headers)
                operation = found.json()['operation']
                self.assertEqual(operation['operation_id'], created.json()['operation_id'])
                listed = await client.get(api.PREFIX + '/operations', headers=headers, params={'status': 'pending', 'binding_id': binding})
                self.assertEqual(listed.json()['items'][0]['operation_id'], operation['operation_id'])
                resolve = {'action': 'cancel_remaining', 'part_id': None, 'binding_id': None, 'attempt_id': None,
                           'resolution': None, 'observation_ids': [], 'reason': 'fake cancel', 'expected_revision': operation['revision']}
                resolve_key = str(uuid4())
                resolve_path = api.PREFIX + '/operations/' + operation['operation_id'] + '/resolve'
                cancelled = await client.post(resolve_path, json=resolve, headers={**headers, 'idempotency-key': resolve_key})
                self.assertEqual(cancelled.status_code, 200, cancelled.text)
                self.assertEqual(cancelled.json()['operation']['status'], 'cancelled')
                replay = await client.post(resolve_path, json=resolve, headers={**headers, 'idempotency-key': resolve_key})
                self.assertEqual(replay.json(), cancelled.json())

    async def test_429_without_delay_never_retries_automatically(self):
        import platform_pg_telegram_worker as worker
        root, key, binding = await self.setup_data()
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [],
            'delivery_mode': 'separate', 'caption_file_id': None})
        body, key_id = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def action(db): return await operations.create(db, root, key_id, body)
        result = await roles.execute(self.sessions, key, key_id, 'POST:send', body, action, success_status=202)
        class Fake:
            calls = 0
            async def check(self, token, chat): return True
            async def send(self, token, chat, part, attachment):
                self.calls += 1
                return {'trusted': True, 'body': {'ok': False, 'error_code': 429}}
        fake = Fake()
        runner = worker.Worker(self.engine, root, fake)
        self.assertTrue(await runner.start())
        self.assertTrue(await runner.run_once())
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
            await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
        self.assertFalse(await runner.run_once())
        self.assertEqual(fake.calls, 1)
        op = (await operations.get(self.sessions, operation_id=result[1]['operation_id']))['operation']
        part = op['recipients'][0]['parts'][0]
        self.assertEqual(part['attempts'][0]['retry_after_seconds'], None)
        self.assertEqual(part['pause_reason'], 'rate_limit')
        await runner.stop()

    async def test_history_filters_pagination_and_invalid_inputs(self):
        root, key, binding = await self.setup_data()
        for message in ('first', 'second', 'third'):
            saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': message,
                'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None})
            body, command_key = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
            async def action(db): return await operations.create(db, root, command_key, body)
            self.assertEqual((await roles.execute(self.sessions, key, command_key, 'POST:send', body, action, success_status=202))[0], 202)
        first = await operations.list_operations(self.sessions, QueryParams({'limit': '2', 'binding_id': binding, 'bot_id': '42', 'internal_chat_id': '2', 'status': 'pending'}))
        self.assertEqual(len(first['items']), 2)
        q = {'limit': '2', 'binding_id': binding, 'bot_id': '42', 'internal_chat_id': '2', 'status': 'pending', 'cursor': first['next_cursor']}
        second = await operations.list_operations(self.sessions, QueryParams(q))
        self.assertEqual(len(second['items']), 1)
        self.assertIsNone(second['next_cursor'])
        self.assertFalse({i['operation_id'] for i in first['items']} & {i['operation_id'] for i in second['items']})
        for q in ({'bot_id': '41'}, {'status': 'cancelled'}, {'binding_id': str(uuid4())}, {'internal_chat_id': '3'},
                  {'from': '2099-01-01T00:00:00Z'}, {'to': '2000-01-01T00:00:00Z'}):
            self.assertEqual((await operations.list_operations(self.sessions, QueryParams(q)))['items'], [])
        for q in ({'limit': '0'}, {'limit': '101'}, {'limit': 'x'}, {'other': '1'}, {'binding_id': 'bad'},
                  {'internal_chat_id': '-1'}, {'bot_id': '01'}, {'status': 'wrong'}, {'from': 'bad'},
                  {'from': '2025-01-01T00:00:00Z', 'to': '2024-01-01T00:00:00Z'}, {'cursor': 'bad'}):
            with self.subTest(query=q), self.assertRaises(telegram.TelegramError):
                await operations.list_operations(self.sessions, QueryParams(q))
        with self.assertRaises(telegram.TelegramError):
            await operations.get(self.sessions, operation_id=str(uuid4()))
        with self.assertRaises(telegram.TelegramError):
            await operations.get(self.sessions, operation_id='bad')

    async def test_resolve_rejects_stale_or_inapplicable_decisions(self):
        root, key, binding = await self.setup_data()
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None})
        body, command_key = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def create(db): return await operations.create(db, root, command_key, body)
        op_id = (await roles.execute(self.sessions, key, command_key, 'POST:send', body, create, success_status=202))[1]['operation_id']
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        part = op['recipients'][0]['parts'][0]
        base = {'action': 'confirm_sent', 'part_id': part['part_id'], 'binding_id': None, 'attempt_id': part['attempts'][0]['attempt_id'],
                'resolution': None, 'observation_ids': [], 'reason': 'reviewed', 'expected_revision': op['revision']}
        variants = [base, {**base, 'action': 'confirm_rejected'},
                    {**base, 'action': 'retry_rejected', 'attempt_id': None},
                    {**base, 'action': 'acknowledge_duplicate', 'attempt_id': None},
                    {**base, 'action': 'resolve_late_conflict', 'resolution': 'confirm_sent', 'observation_ids': [str(uuid4())]},
                    {**base, 'part_id': str(uuid4())}, {**base, 'expected_revision': str(uuid4())}]
        for payload in variants:
            async def action(db): return await operations.resolve(db, root, op_id, payload, 'employee')
            status, result = await roles.execute(self.sessions, key, str(uuid4()), 'POST:resolve', payload, action)
            self.assertIn(status, (404, 409), result)
        malformed = [dict(base, reason=''), dict(base, action='unknown'), dict(base, binding_id=binding),
                     dict(base, observation_ids=['bad']), dict(base, expected_revision=''),
                     dict(base, action='cancel_remaining'), dict(base, action='retry_rejected'),
                     dict(base, action='resolve_late_conflict', resolution='bad', observation_ids=[str(uuid4())])]
        for payload in malformed:
            self.assertFalse(operations.valid_resolve(payload), payload)

    async def test_slow_send_does_not_block_other_chat_or_repeat(self):
        import json
        import platform_pg_telegram_worker as worker
        root, key, first = await self.setup_data()
        second, ns = str(uuid4()), str(uuid4())
        provenance = {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
                      'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE chats SET recipient=1 WHERE id=3'))
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,
                internal_chat_id,linked_at,telegram_title,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-66','42','active',3,now(),'Other','group',CAST(:p AS jsonb))"""),
                {'id': second, 'ns': ns, 'p': json.dumps(provenance)})
        saved = await preview.preview(self.sessions, root, {'binding_ids': [first, second], 'text': 'hello', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None})
        body, command_key = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def create(db): return await operations.create(db, root, command_key, body)
        op_id = (await roles.execute(self.sessions, key, command_key, 'POST:send', body, create, success_status=202))[1]['operation_id']
        entered, release = asyncio.Event(), asyncio.Event()
        class Fake:
            calls = []
            async def check(self, token, chat): return True
            async def send(self, token, chat, part, attachment):
                self.calls.append(chat)
                if chat == '-66':
                    entered.set()
                    await release.wait()
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 9}}}
        fake = Fake()
        runner = worker.Worker(self.engine, root, fake)
        self.assertTrue(await runner.start())
        a = asyncio.create_task(runner.run_once())
        await asyncio.wait_for(entered.wait(), 5)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
        self.assertTrue(await asyncio.wait_for(runner.run_once(), 5))
        self.assertEqual(fake.calls, ['-66', '-55'])
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        self.assertEqual(op['status'], 'in_flight')
        self.assertFalse(await runner.run_once())
        self.assertEqual(fake.calls, ['-66', '-55'])
        release.set()
        self.assertTrue(await a)
        self.assertEqual((await operations.get(self.sessions, operation_id=op_id))['operation']['status'], 'completed')
        await runner.stop()

    async def test_manual_pause_persists_while_other_address_advances(self):
        import json
        import platform_pg_telegram_worker as worker
        root, key, first = await self.setup_data()
        second, ns = str(uuid4()), str(uuid4())
        provenance = {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42', 'run_id': str(uuid4()),
                      'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE chats SET recipient=1 WHERE id=3'))
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,
                internal_chat_id,linked_at,telegram_title,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-66','42','active',3,now(),'Other','group',CAST(:p AS jsonb))"""),
                {'id': second, 'ns': ns, 'p': json.dumps(provenance)})
        saved = await preview.preview(self.sessions, root, {'binding_ids': [first, second], 'text': 'hello', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None})
        body, command_key = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def create(db): return await operations.create(db, root, command_key, body)
        op_id = (await roles.execute(self.sessions, key, command_key, 'POST:send', body, create, success_status=202))[1]['operation_id']
        class Fake:
            checks, calls = [], []
            async def check(self, token, chat):
                self.checks.append(chat)
                return chat != '-66'
            async def send(self, token, chat, part, attachment):
                self.calls.append(chat)
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 7}}}
        fake = Fake()
        runner = worker.Worker(self.engine, root, fake)
        self.assertTrue(await runner.start())
        self.assertFalse(await runner.run_once())
        self.assertTrue(await runner.run_once())
        for _ in range(3): self.assertFalse(await runner.run_once())
        self.assertEqual(fake.checks, ['-66', '-55'])
        self.assertEqual(fake.calls, ['-55'])
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        self.assertEqual(next(r for r in op['recipients'] if r['telegram_chat_id'] == '-66')['pause_reason'], 'manual_review')
        await runner.stop()

    async def test_slow_preflight_reserves_component_not_worker(self):
        import json
        import platform_pg_telegram_worker as worker
        root, key, first = await self.setup_data()
        second, ns = str(uuid4()), str(uuid4())
        provenance = {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
                      'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE chats SET recipient=1 WHERE id=3'))
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,
                internal_chat_id,linked_at,telegram_title,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-66','42','active',3,now(),'Other','group',CAST(:p AS jsonb))"""),
                {'id': second, 'ns': ns, 'p': json.dumps(provenance)})
        saved = await preview.preview(self.sessions, root, {'binding_ids': [first, second], 'text': 'hello', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None})
        body, command_key = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def create(db): return await operations.create(db, root, command_key, body)
        op_id = (await roles.execute(self.sessions, key, command_key, 'POST:send', body, create, success_status=202))[1]['operation_id']
        entered, release = asyncio.Event(), asyncio.Event()
        class Fake:
            calls = []
            async def check(self, token, chat):
                if chat == '-66':
                    entered.set()
                    await release.wait()
                return True
            async def send(self, token, chat, part, attachment):
                self.calls.append(chat)
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 9}}}
        fake = Fake()
        runner = worker.Worker(self.engine, root, fake)
        self.assertTrue(await runner.start())
        a = asyncio.create_task(runner.run_once())
        await asyncio.wait_for(entered.wait(), 5)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
        self.assertTrue(await asyncio.wait_for(runner.run_once(), 5))
        self.assertEqual(fake.calls, ['-55'])
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        self.assertEqual(op['status'], 'partial')
        self.assertFalse(await runner.run_once())
        self.assertEqual(fake.calls, ['-55'])
        release.set()
        self.assertFalse(await a)  # B changed the shared operation revision during preflight.
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
        self.assertTrue(await runner.run_once())
        self.assertEqual(fake.calls, ['-55', '-66'])
        self.assertEqual((await operations.get(self.sessions, operation_id=op_id))['operation']['status'], 'completed')
        await runner.stop()


    async def test_two_in_flight_responses_survive_owner_loss(self):
        import json
        import platform_pg_telegram_worker as worker
        root, key, first = await self.setup_data()
        second, ns = str(uuid4()), str(uuid4())
        provenance = {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
                      'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE chats SET recipient=1 WHERE id=3'))
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,
                internal_chat_id,linked_at,telegram_title,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-66','42','active',3,now(),'Other','group',CAST(:p AS jsonb))"""),
                {'id': second, 'ns': ns, 'p': json.dumps(provenance)})
        saved = await preview.preview(self.sessions, root, {'binding_ids': [first, second], 'text': 'hello', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None})
        body, command_key = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def create(db): return await operations.create(db, root, command_key, body)
        op_id = (await roles.execute(self.sessions, key, command_key, 'POST:send', body, create, success_status=202))[1]['operation_id']
        entered, second_entered, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        class Fake:
            calls = []
            async def check(self, token, chat): return True
            async def send(self, token, chat, part, attachment):
                self.calls.append(chat)
                if chat == '-66': entered.set()
                else: second_entered.set()
                await release.wait()
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 9}}}
        fake = Fake()
        runner = worker.Worker(self.engine, root, fake)
        self.assertTrue(await runner.start())
        a = asyncio.create_task(runner.run_once())
        await asyncio.wait_for(entered.wait(), 5)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
        b = asyncio.create_task(runner.run_once())
        await asyncio.wait_for(second_entered.wait(), 5)
        self.assertEqual(fake.calls, ['-66', '-55'])
        await runner.connection.invalidate()
        release.set()
        outcomes = await asyncio.gather(a, b, return_exceptions=True)
        self.assertTrue(all(isinstance(outcome, Exception) for outcome in outcomes))
        self.assertTrue(await worker.attest_stopped(self.engine, actor_id='synthetic', reason='fake sends completed', stopped=True))
        operation = (await operations.get(self.sessions, operation_id=op_id))['operation']
        self.assertEqual(operation['status'], 'unknown')
        for recipient in operation['recipients']:
            part = recipient['parts'][0]
            self.assertEqual(part['attempts'][0]['state'], 'unknown')
            self.assertEqual([o['result'] for o in part['late_observations']], ['accepted'])


    async def test_late_migration_links_in_flight_addresses(self):
        import json
        import platform_pg_telegram_worker as worker
        root, key, first = await self.setup_data()
        second, ns = str(uuid4()), str(uuid4())
        provenance = {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42',
                      'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE chats SET recipient=1 WHERE id=3'))
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,
                internal_chat_id,linked_at,telegram_title,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-66','42','active',3,now(),'Other','group',CAST(:p AS jsonb))"""),
                {'id': second, 'ns': ns, 'p': json.dumps(provenance)})
        saved = await preview.preview(self.sessions, root, {'binding_ids': [first, second], 'text': 'hello', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None})
        body, command_key = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def create(db): return await operations.create(db, root, command_key, body)
        op_id = (await roles.execute(self.sessions, key, command_key, 'POST:send', body, create, success_status=202))[1]['operation_id']
        entered, second_entered, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        class Fake:
            calls = []
            async def check(self, token, chat): return True
            async def send(self, token, chat, part, attachment):
                self.calls.append(chat)
                if chat == '-66': entered.set()
                else: second_entered.set()
                await release.wait()
                if chat == '-66':
                    return {'trusted': True, 'body': {'ok': False, 'error_code': 400, 'parameters': {'migrate_to_chat_id': -55}}}
                await asyncio.sleep(.05)
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 9}}}
        fake = Fake()
        runner = worker.Worker(self.engine, root, fake)
        self.assertTrue(await runner.start())
        a = asyncio.create_task(runner.run_once())
        await asyncio.wait_for(entered.wait(), 5)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
        b = asyncio.create_task(runner.run_once())
        await asyncio.wait_for(second_entered.wait(), 5)
        self.assertEqual(fake.calls, ['-66', '-55'])
        await runner.connection.invalidate()
        release.set()
        outcomes = await asyncio.gather(a, b, return_exceptions=True)
        self.assertTrue(all(isinstance(outcome, Exception) for outcome in outcomes))
        self.assertTrue(await worker.attest_stopped(self.engine, actor_id='synthetic', reason='fake sends completed', stopped=True))
        operation = (await operations.get(self.sessions, operation_id=op_id))['operation']
        self.assertEqual(operation['status'], 'unknown')
        for recipient in operation['recipients']:
            part = recipient['parts'][0]
            self.assertEqual(part['attempts'][0]['state'], 'unknown')
            self.assertEqual([o['result'] for o in part['late_observations']], ['rejected' if recipient['telegram_chat_id'] == '-66' else 'accepted'])
        async with self.sessions() as db:
            self.assertTrue(await db.scalar(text('SELECT conflict FROM telegram_delivery_chat_migrations')))


    async def test_confirmation_fails_closed_on_snapshot_changes(self):
        root, key, binding = await self.setup_data()
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'hello', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None})
        body = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}
        changes = [
            ("UPDATE telegram_bot_settings SET revision=gen_random_uuid()", {}),
            ("UPDATE chats SET recipient=0 WHERE id=2", {}),
            ("UPDATE telegram_bindings SET revision=gen_random_uuid() WHERE binding_id=CAST(:id AS uuid)", {'id': binding}),
            ("UPDATE telegram_bindings SET lifecycle='historical',internal_chat_id=NULL,linked_at=NULL WHERE binding_id=CAST(:id AS uuid)", {'id': binding}),
            ("UPDATE telegram_bindings SET provenance='{}'::jsonb WHERE binding_id=CAST(:id AS uuid)", {'id': binding}),
        ]
        for sql, parameters in changes:
            with self.subTest(sql=sql), self.assertRaises(telegram.TelegramError) as error:
                async with self.sessions.begin() as db:
                    await db.execute(text(sql), parameters)
                    await operations.create(db, root, str(uuid4()), body)
            self.assertEqual(error.exception.code, 'snapshot_stale')
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_operations')), 0)

    async def test_http_history_and_command_errors_are_safe(self):
        from fastapi import FastAPI, Request
        from httpx import ASGITransport, AsyncClient
        from unittest.mock import AsyncMock
        import fastapi_pg_telegram as api
        root, key, binding = await self.setup_data()
        async def access(request: Request): request.state.trading_actor = {'id': 'employee'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access, root))
        headers = {'idempotency-key': str(uuid4())}
        body = {'preview_id': str(uuid4()), 'expected_revision': str(uuid4())}
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            for path in ['/operations/by-key/' + str(uuid4()), '/operations/' + str(uuid4())]:
                self.assertEqual((await client.get(api.PREFIX + path)).status_code, 404)
                with patch.object(operations, 'get', new=AsyncMock(side_effect=RuntimeError('secret detail'))):
                    response = await client.get(api.PREFIX + path)
                    self.assertEqual(response.status_code, 503)
                    self.assertNotIn('secret detail', response.text)
            self.assertEqual((await client.get(api.PREFIX + '/operations', params={'limit': '0'})).status_code, 422)
            with patch.object(operations, 'list_operations', new=AsyncMock(side_effect=RuntimeError('secret detail'))):
                response = await client.get(api.PREFIX + '/operations')
                self.assertEqual(response.status_code, 503)
                self.assertNotIn('secret detail', response.text)
            send = api.PREFIX + '/messages/send'
            self.assertEqual((await client.post(send, json=body)).status_code, 422)
            with patch.object(api, '_body', new=AsyncMock(side_effect=api.RequestTooLarge())):
                self.assertEqual((await client.post(send, json=body, headers=headers)).status_code, 413)
            with patch.object(telegram, 'load_key', side_effect=OSError('sensitive')):
                self.assertEqual((await client.post(send, json=body, headers=headers)).status_code, 503)
            with patch.object(telegram, 'load_key', return_value=key), patch.object(roles, 'execute', new=AsyncMock(side_effect=RuntimeError('sensitive'))):
                response = await client.post(send, json=body, headers=headers)
                self.assertEqual(response.status_code, 503)
                self.assertNotIn('sensitive', response.text)

    async def test_migration_review_cas_audit_replay_and_late_reblocking(self):
        import json
        import platform_pg_telegram_worker as worker
        root, key, first = await self.setup_data()
        second, ns = str(uuid4()), str(uuid4())
        provenance = {'identity': 'confirmed', 'archive_namespace': ns, 'observer_bot_id': '42', 'run_id': str(uuid4()),
                      'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE chats SET recipient=1 WHERE id=3'))
            await db.execute(text("""INSERT INTO telegram_bindings(binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,
                internal_chat_id,linked_at,telegram_title,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'-66','42','active',3,now(),'Other','group',CAST(:p AS jsonb))"""),
                {'id': second, 'ns': ns, 'p': json.dumps(provenance)})
        saved = await preview.preview(self.sessions, root, {'binding_ids': [first, second], 'text': 'hello', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None})
        body, command_key = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def create(db): return await operations.create(db, root, command_key, body)
        op_id = (await roles.execute(self.sessions, key, command_key, 'POST:send', body, create, success_status=202))[1]['operation_id']
        operation = (await operations.get(self.sessions, operation_id=op_id))['operation']
        old = next(r for r in operation['recipients'] if r['telegram_chat_id'] == '-55')
        new = next(r for r in operation['recipients'] if r['telegram_chat_id'] == '-66')
        old_part, new_part = old['parts'][0], new['parts'][0]
        pending_old = {**old_part, 'part_id': str(uuid4()), 'attempts': [operations._attempt()],
                       'decisions': [], 'late_observations': [], 'pause_reason': 'chat_migrated'}
        old['parts'].append(pending_old)
        old_part['attempts'][0]['state'] = 'unknown'
        new_part['attempts'][0]['state'] = 'accepted'
        old_part['pause_reason'] = new_part['pause_reason'] = 'chat_migrated'
        operations._aggregate(operation)
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE telegram_operations SET snapshot=CAST(:snapshot AS jsonb) WHERE operation_id=CAST(:id AS uuid)'),
                             {'snapshot': json.dumps(operation), 'id': op_id})
            await db.execute(text('''INSERT INTO telegram_delivery_chat_migrations(old_chat_id,new_chat_id,conflict,operation_id,attempt_id)
                VALUES ('-55','-66',TRUE,CAST(:op AS uuid),CAST(:attempt AS uuid))'''),
                {'op': op_id, 'attempt': old_part['attempts'][0]['attempt_id']})
        review = await operations.get_migration_review(self.sessions, '-55')
        self.assertTrue(review['conflict'])
        self.assertEqual(review['chat_ids'], ['-66', '-55'])
        self.assertEqual(len(review['attempts']), 3)
        from fastapi import FastAPI, Request
        from httpx import ASGITransport, AsyncClient
        import fastapi_pg_telegram as api
        async def access(request: Request): request.state.trading_actor = {'id': 'operator'}
        app = FastAPI()
        app.include_router(api.pg_telegram(self.sessions, access, root))
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            path = api.PREFIX + '/migration-reviews/-55'
            self.assertEqual((await client.get(path)).json(), review)
            self.assertEqual((await client.get(api.PREFIX + '/migration-reviews/00')).status_code, 422)
            self.assertEqual((await client.get(api.PREFIX + '/migration-reviews/-999')).status_code, 404)
            request_body = {'expected_revision': review['revision'], 'reason': 'checked'}
            with patch.object(telegram, 'load_key', return_value=key):
                response = await client.post(path + '/confirm', json=request_body, headers={'idempotency-key': str(uuid4())})
                self.assertEqual((response.status_code, response.json()['code']), (409, 'operation_blocked'))
            self.assertEqual((await client.post(path + '/confirm', json=request_body)).status_code, 422)
            from unittest.mock import AsyncMock
            with patch.object(api, '_body', new=AsyncMock(side_effect=api.RequestTooLarge())):
                self.assertEqual((await client.post(path + '/confirm', json=request_body,
                    headers={'idempotency-key': str(uuid4())})).status_code, 413)
            with patch.object(telegram, 'load_key', side_effect=OSError('secret')):
                response = await client.post(path + '/confirm', json=request_body, headers={'idempotency-key': str(uuid4())})
                self.assertEqual(response.status_code, 503)
                self.assertNotIn('secret', response.text)
            with patch.object(telegram, 'load_key', return_value=key), patch.object(roles, 'execute', new=AsyncMock(side_effect=RuntimeError('secret'))):
                response = await client.post(path + '/confirm', json=request_body, headers={'idempotency-key': str(uuid4())})
                self.assertEqual(response.status_code, 503)
                self.assertNotIn('secret', response.text)
            with patch.object(operations, 'get_migration_review', new=AsyncMock(side_effect=RuntimeError('secret'))):
                response = await client.get(path)
                self.assertEqual(response.status_code, 503)
                self.assertNotIn('secret', response.text)
        confirm = {'expected_revision': review['revision'], 'reason': 'reviewed synthetic evidence'}
        for invalid in ({**confirm, 'reason': ''}, {**confirm, 'expected_revision': 'bad'},
                        {**confirm, 'expected_revision': 'G' * 64}, {**confirm, 'extra': 1}):
            self.assertFalse(operations.valid_migration_review(invalid))
        for invalid in ('0', '-0', '01', 'x', '9223372036854775808'):
            self.assertFalse(operations.valid_migration_chat_id(invalid))
        async def confirm_action(db): return await operations.confirm_migration_review(db, '-55', confirm, 'operator')
        blocked = await roles.execute(self.sessions, key, str(uuid4()), 'POST:review', confirm, confirm_action)
        self.assertEqual(blocked, (409, {'code': 'operation_blocked'}))
        import copy
        for kind in ('in_flight', 'late_conflict', 'duplicate_risk'):
            modified = copy.deepcopy(operation)
            target = next(r for r in modified['recipients'] if r['telegram_chat_id'] == '-55')['parts'][0]
            target['attempts'][0]['state'] = 'accepted'
            if kind == 'in_flight':
                target['attempts'][0]['state'] = 'in_flight'
            elif kind == 'late_conflict':
                target['attempts'][0]['late_conflict'] = True
            else:
                target['duplicate_risk'] = 'unresolved'
            with self.subTest(kind=kind), self.assertRaises(telegram.TelegramError) as error:
                async with self.sessions.begin() as db:
                    await db.execute(text('UPDATE telegram_operations SET snapshot=CAST(:snapshot AS jsonb) WHERE operation_id=CAST(:id AS uuid)'),
                                     {'snapshot': json.dumps(modified), 'id': op_id})
                    current_review, _ = await operations._migration_review_locked(db, '-55')
                    await operations.confirm_migration_review(db, '-55', {'expected_revision': current_review['revision'], 'reason': 'review'}, 'operator')
            self.assertEqual(error.exception.code, 'operation_blocked')
        resolve = {'action': 'confirm_sent', 'part_id': old_part['part_id'], 'binding_id': None,
                   'attempt_id': old_part['attempts'][0]['attempt_id'], 'resolution': None, 'observation_ids': [],
                   'reason': 'confirmed delivered', 'expected_revision': operation['revision']}
        async def decide(db): return await operations.resolve(db, root, op_id, resolve, 'operator')
        self.assertEqual((await roles.execute(self.sessions, key, str(uuid4()), 'POST:resolve', resolve, decide))[0], 200)
        self.assertEqual(await roles.execute(self.sessions, key, str(uuid4()), 'POST:review', confirm, confirm_action),
                         (409, {'code': 'revision_conflict'}))
        review = await operations.get_migration_review(self.sessions, '-66')
        confirm['expected_revision'] = review['revision']
        request_key = str(uuid4())
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://local') as client:
            with patch.object(telegram, 'load_key', return_value=key):
                response, replay = await asyncio.gather(
                    client.post(path + '/confirm', json=confirm, headers={'idempotency-key': request_key}),
                    client.post(path + '/confirm', json=confirm, headers={'idempotency-key': request_key}))
                outcome, concurrent_replay = (response.status_code, response.json()), (replay.status_code, replay.json())
                changed = await client.post(path + '/confirm', json={**confirm, 'reason': 'different'}, headers={'idempotency-key': request_key})
                self.assertEqual((changed.status_code, changed.json()['code']), (409, 'idempotency_conflict'))
        self.assertEqual(outcome[0], 200)
        self.assertEqual(concurrent_replay, outcome)
        self.assertFalse(outcome[1]['conflict'])
        self.assertEqual(len(outcome[1]['decisions']), 1)
        self.assertEqual(outcome[1]['decisions'][0]['actor_id'], 'operator')
        self.assertEqual(outcome[1]['decisions'][0]['reason'], 'reviewed synthetic evidence')
        after_review = (await operations.get(self.sessions, operation_id=op_id))['operation']
        old_after = next(r for r in after_review['recipients'] if r['telegram_chat_id'] == '-55')
        self.assertEqual(old_after['parts'][1]['pause_reason'], 'chat_migrated')
        class Fake:
            calls = []
            async def check(self, token, chat): self.calls.append(('check', chat)); return True
            async def send(self, token, chat, part, attachment): self.calls.append(('send', chat)); return {}
        fake = Fake()
        runner = worker.Worker(self.engine, root, fake)
        self.assertTrue(await runner.start())
        self.assertFalse(await runner.run_once())
        self.assertEqual(fake.calls, [])
        await runner.stop()
        async def old_snapshot(db): return await operations.create(db, root, str(uuid4()), body)
        self.assertEqual((await roles.execute(self.sessions, key, str(uuid4()), 'POST:new', body, old_snapshot))[0], 409)
        self.assertEqual(await roles.execute(self.sessions, key, request_key, 'POST:' + path + '/confirm', confirm, confirm_action), outcome)
        async with self.sessions() as db:
            audit = (await db.execute(text('SELECT actor_id,reason,attempts FROM telegram_delivery_migration_reviews'))).one()
            self.assertEqual((audit.actor_id, audit.reason), ('operator', 'reviewed synthetic evidence'))
            self.assertEqual(len(audit.attempts), 3)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_delivery_chat_migrations')), 1)
        await worker.observe_late(self.sessions, old_part['attempts'][0]['attempt_id'], 'rejected')
        review = await operations.get_migration_review(self.sessions, '-55')
        self.assertTrue(review['conflict'])
        self.assertNotEqual(review['revision'], outcome[1]['revision'])
        self.assertTrue(next(a for a in review['attempts'] if a['attempt_id'] == old_part['attempts'][0]['attempt_id'])['late_conflict'])
        current = (await operations.get(self.sessions, operation_id=op_id))['operation']
        current_part = next(r for r in current['recipients'] if r['telegram_chat_id'] == '-55')['parts'][0]
        resolution = {**resolve, 'action': 'resolve_late_conflict', 'resolution': 'confirm_rejected',
                      'observation_ids': [current_part['late_observations'][0]['observation_id']], 'expected_revision': current['revision']}
        async def settle(db): return await operations.resolve(db, root, op_id, resolution, 'operator')
        settled = await roles.execute(self.sessions, key, str(uuid4()), 'POST:resolve', resolution, settle)
        self.assertEqual(settled[0], 200)
        retry = {**resolution, 'action': 'retry_rejected', 'attempt_id': None, 'resolution': None,
                 'observation_ids': [], 'expected_revision': settled[1]['operation']['revision']}
        async def retry_old(db): return await operations.resolve(db, root, op_id, retry, 'operator')
        self.assertEqual(await roles.execute(self.sessions, key, str(uuid4()), 'POST:resolve', retry, retry_old),
                         (409, {'code': 'snapshot_stale'}))
        review = await operations.get_migration_review(self.sessions, '-55')
        confirm['expected_revision'] = review['revision']
        async with self.sessions.begin() as guard:
            await guard.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('telegram.delivery.graph',0))"))
            late = asyncio.create_task(worker.observe_late(self.sessions, old_part['attempts'][0]['attempt_id'], 'accepted', '123'))
            await asyncio.sleep(.05)
            racing_confirm = asyncio.create_task(roles.execute(self.sessions, key, str(uuid4()), 'POST:review', confirm, confirm_action))
            await asyncio.sleep(.05)
            self.assertFalse(late.done())
            self.assertFalse(racing_confirm.done())
        await late
        self.assertEqual(await racing_confirm, (409, {'code': 'revision_conflict'}))

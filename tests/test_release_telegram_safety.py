"""Release regressions: fail closed on ambiguous Telegram and storage failures."""
import asyncio
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url

import platform_pg_telegram as telegram
import platform_pg_telegram_files as files
import platform_pg_telegram_operations as operations
import platform_pg_telegram_preview as preview
import platform_pg_telegram_roles as roles
import platform_pg_telegram_worker as worker
import test_telegram_stage3_roles as previous
import test_telegram_stage6_preview as stage6


async def _isolated_setup(case):
    url = make_url(previous.URL)
    if (url.drivername != 'postgresql+asyncpg' or url.host not in ('127.0.0.1', 'localhost', '::1')
            or not url.database or 'synthetic' not in url.database.lower()):
        raise RuntimeError('TELEGRAM_STAGE1_TEST_DATABASE_URL must name a local synthetic PostgreSQL database')
    await previous.StageThree.asyncSetUp(case)
    # Added first so workers and their tasks are cleaned up before the schema.
    case.addAsyncCleanup(previous.StageThree.asyncTearDown, case)


def _managed_worker(case, root, transport):
    runner = worker.Worker(case.engine, root, transport)
    async def cleanup():
        connection = runner.connection
        if connection is None:
            return
        try:
            await runner.stop()
        except Exception:
            # A failed assertion must not leave a session-level advisory lock.
            try:
                await connection.invalidate()
            finally:
                await connection.close()
                runner.connection = None
                runner.active = False
    case.addAsyncCleanup(cleanup)
    return runner


def _managed_task(case, awaitable, release):
    task = asyncio.create_task(awaitable)
    async def cleanup():
        release.set()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=3)
        except (Exception, asyncio.CancelledError):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    # LIFO cleanup: release and join this task before stopping its worker.
    case.addAsyncCleanup(cleanup)
    return task


class ReleaseFixtureSafety(unittest.IsolatedAsyncioTestCase):
    async def test_fixture_rejects_nonlocal_or_non_synthetic_database(self):
        for url in ('postgresql+asyncpg://test@remote.example/synthetic_test',
                    'postgresql+asyncpg://test@127.0.0.1/production'):
            with self.subTest(url=url), patch.object(previous, 'URL', url), self.assertRaises(RuntimeError):
                await _isolated_setup(self)


@unittest.skipUnless(previous.URL, 'set TELEGRAM_STAGE1_TEST_DATABASE_URL to a local synthetic PostgreSQL database')
class ReleaseTelegramSafety(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = _isolated_setup
    setup_data = stage6.StageSix.setup_data

    async def enqueue(self, root, key, binding, file_ids=()):
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': 'synthetic',
            'file_ids': list(file_ids), 'delivery_mode': 'separate', 'caption_file_id': None})
        body, command_key = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}, str(uuid4())
        async def create(db): return await operations.create(db, root, command_key, body)
        result = await roles.execute(self.sessions, key, command_key, 'POST:send', body, create, success_status=202)
        self.assertEqual(result[0], 202)
        return result[1]['operation_id']

    async def test_transport_failures_never_invent_delivery_or_retry(self):
        root, key, binding = await self.setup_data()
        op_id = await self.enqueue(root, key, binding)
        class Fake:
            calls = 0
            async def check(self, token, chat): return True
            async def send(self, token, chat, part, attachment):
                self.calls += 1
                raise TimeoutError('synthetic timeout')
        fake = Fake(); runner = _managed_worker(self, root, fake)
        self.assertTrue(await runner.start())
        self.assertTrue(await runner.run_once())
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
            await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
        for _ in range(3): self.assertFalse(await runner.run_once())
        self.assertEqual(fake.calls, 1)
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        self.assertEqual(op['status'], 'unknown')
        self.assertEqual(op['recipients'][0]['parts'][0]['attempts'][0]['reason_code'], 'network_ambiguous')
        await runner.stop()

    async def test_preflight_error_remains_paused_and_does_not_send(self):
        root, key, binding = await self.setup_data()
        op_id = await self.enqueue(root, key, binding)
        class Fake:
            calls = 0
            sends = 0
            async def check(self, token, chat):
                self.calls += 1
                raise OSError('synthetic preflight failure')
            async def send(self, *args): self.sends += 1; return {}
        fake = Fake(); runner = _managed_worker(self, root, fake)
        self.assertTrue(await runner.start())
        self.assertFalse(await runner.run_once())
        self.assertFalse(await runner.run_once())
        self.assertEqual((fake.calls, fake.sends), (1, 0))
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        self.assertEqual(op['recipients'][0]['parts'][0]['pause_reason'], 'manual_review')
        await runner.stop()

    async def test_attachment_lost_after_admission_stays_pending_without_network(self):
        root, key, binding = await self.setup_data()
        upload_key = str(uuid4())
        async def upload(db): return await files.save_bytes(db, root, upload_key, 'fake.txt', 'text/plain', b'fake')
        saved = (await roles.execute(self.sessions, key, upload_key, 'upload', {}, upload, success_status=201))[1]['file']
        # File is the first part so the failpoint is after durable admission but before send.
        snap = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': '', 'file_ids': [saved['file_id']],
            'delivery_mode': 'separate', 'caption_file_id': None})
        body, command_key = {'preview_id': snap['preview_id'], 'expected_revision': snap['revision']}, str(uuid4())
        async def create(db): return await operations.create(db, root, command_key, body)
        op_id = (await roles.execute(self.sessions, key, command_key, 'POST:send', body, create, success_status=202))[1]['operation_id']
        class Fake:
            calls = 0
            async def check(self, token, chat): return True
            async def send(self, *args): self.calls += 1; return {}
        fake = Fake(); runner = _managed_worker(self, root, fake)
        self.assertTrue(await runner.start())
        original = worker.incoming._file_data
        def fail_after_admission(*args, **kwargs):
            if kwargs.get('copy') is True:
                raise FileNotFoundError('synthetic')
            return original(*args, **kwargs)
        with patch.object(worker.incoming, '_file_data', side_effect=fail_after_admission):
            self.assertTrue(await runner.run_once())
        self.assertEqual(fake.calls, 0)
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        part = op['recipients'][0]['parts'][0]
        self.assertEqual(part['attempts'][0]['state'], 'pending')
        self.assertEqual(part['pause_reason'], 'file_unavailable')
        self.assertFalse(await runner.run_once())
        await runner.stop()

    async def test_guard_rejects_second_owner_and_unproven_attestation(self):
        root, _, _ = await self.setup_data()
        first = _managed_worker(self, root, None)
        second = _managed_worker(self, root, None)
        self.assertTrue(await first.start())
        self.assertFalse(await second.start())
        with self.assertRaises(telegram.TelegramError) as error:
            await worker.attest_stopped(self.engine, actor_id='fake', reason='not stopped', stopped=True)
        self.assertEqual(error.exception.code, 'operation_blocked')
        await first.stop()
        await first.stop()
        self.assertTrue(await second.start())
        await second.stop()

    async def test_invalid_and_unmatched_late_observations_are_rejected(self):
        for attempt, outcome, identifier, kwargs in [
            ('bad', 'accepted', '1', {}), (str(uuid4()), 'accepted', '0', {}),
            (str(uuid4()), 'accepted', '1', {'migration_chat_id': '-55'}),
            (str(uuid4()), 'rejected', '1', {}), (str(uuid4()), 'rejected', None, {'reason_code': 'other'}),
            (str(uuid4()), 'rejected', None, {'migration_chat_id': 'bad'})]:
            with self.subTest(outcome=outcome, kwargs=kwargs), self.assertRaises(telegram.TelegramError) as error:
                await worker.observe_late(self.sessions, attempt, outcome, identifier, **kwargs)
            self.assertEqual(error.exception.code, 'invalid_request')
        with self.assertRaises(telegram.TelegramError) as error:
            await worker.observe_late(self.sessions, str(uuid4()), 'accepted', '1')
        self.assertEqual(error.exception.code, 'not_found')


class ReleaseTelegramFileSafety(unittest.TestCase):
    def test_upload_validation_and_limits(self):
        import base64
        good = {'name': 'safe.txt', 'mime_type': 'text/plain', 'content_base64': base64.b64encode(b'abc').decode()}
        self.assertEqual(files.decode_upload(good), b'abc')
        for payload in ({**good, 'name': '../escape'}, {**good, 'name': '.'}, {**good, 'name': 'bad\x00name'},
                        {**good, 'mime_type': '\n'}, {**good, 'content_base64': 123}, {'name': 'missing'}):
            with self.subTest(payload=payload), self.assertRaises(telegram.TelegramError) as error:
                files.decode_upload(payload)
            self.assertEqual(error.exception.code, 'invalid_file')
        for content in ('', '!bad!', 'YQ', 'é'):
            with self.subTest(content=content), self.assertRaises(telegram.TelegramError) as error:
                files.decode_upload({**good, 'content_base64': content})
            self.assertEqual(error.exception.code, 'invalid_file')
        with patch.object(files, 'MAX_FILE', 2), self.assertRaises(telegram.TelegramError) as error:
            files.decode_upload(good)
        self.assertEqual(error.exception.code, 'file_too_large')

    def test_registered_source_cannot_escape_or_follow_links(self):
        import os
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            nested = root / 'nested'; nested.mkdir()
            (nested / 'file').write_bytes(b'abc')
            (nested / 'empty').touch()
            (nested / 'link').symlink_to(root / 'nested' / 'file')
            root_fd = files._open_root(root)
            try:
                self.assertEqual(files._source_size(root_fd, 'nested/file'), 3)
                for path in ('../escape', '/absolute', 'nested/../file', 'nested/missing', 'nested/empty', 'nested/link'):
                    with self.subTest(path=path), self.assertRaises(telegram.TelegramError) as error:
                        files._source_size(root_fd, path)
                    self.assertEqual(error.exception.code, 'file_not_available')
                with patch.object(files.os, 'open', side_effect=PermissionError('synthetic')):
                    with self.assertRaises(telegram.TelegramError) as error:
                        files._source_size(root_fd, 'nested/file')
                    self.assertEqual(error.exception.code, 'storage_unavailable')
            finally:
                os.close(root_fd)
            for path in (None, root / 'missing'):
                with self.assertRaises(telegram.TelegramError) as error:
                    files._open_root(path)
                self.assertEqual(error.exception.code, 'storage_unavailable')

    def test_discard_rejects_untrusted_paths_and_keeps_other_files(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            directory = root / 'telegram-notification-files'; directory.mkdir(mode=0o700)
            keep = directory / 'keep'; keep.write_bytes(b'keep')
            with self.assertRaises(telegram.TelegramError):
                files.discard_uncommitted(root, ['telegram-notification-files/../../keep'])
            self.assertEqual(keep.read_bytes(), b'keep')
            missing = ['telegram-notification-files/' + 'a' * 32]
            files.discard_uncommitted(root, missing)
            self.assertEqual(missing, [])
            self.assertEqual(keep.read_bytes(), b'keep')

    def test_registered_file_input_is_closed_and_date_checked(self):
        good = {'document_id': 1, 'term_id': 2, 'offer_date': '2026-11-24', 'document_scope': 'offer'}
        self.assertTrue(files.valid_registered(good))
        for change in ({'document_id': 0}, {'term_id': True}, {'offer_date': '2026-02-30'},
                       {'offer_date': '2026-2-1'}, {'document_scope': 'deal'}, {'extra': 'no'}):
            with self.subTest(change=change): self.assertFalse(files.valid_registered({**good, **change}))


@unittest.skipUnless(previous.URL, 'set TELEGRAM_STAGE1_TEST_DATABASE_URL to a local synthetic PostgreSQL database')
class ReleaseRegisteredSnapshot(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = _isolated_setup
    setup_data = stage6.StageSix.setup_data

    async def test_source_read_errors_before_and_after_publication_roll_back(self):
        import hashlib
        import platform_pg_telegram_archive as archive
        root, key, _ = await self.setup_data()
        (root / 'registered.txt').write_bytes(b'original')
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE terms SET active=1 WHERE id=1'))
            await db.execute(text("""INSERT INTO documents(id,message_id,company_id,name,path,sha256,status)
                VALUES (1,1,1,'registered.txt','registered.txt',:hash,'unverified')"""),
                {'hash': hashlib.sha256(b'original').hexdigest()})
        body = {'document_id': 1, 'term_id': 1, 'offer_date': '2020-01-01', 'document_scope': 'company'}
        original = files.incoming._file_data
        for fail_at in (2, 3):
            count = 0
            def fault(*args, **kwargs):
                nonlocal count
                count += 1
                if count == fail_at: raise archive.ArchiveError('synthetic I/O')
                return original(*args, **kwargs)
            command_key = str(uuid4())
            async def action(db): return await files.save_registered(db, root, command_key, body)
            with self.subTest(fail_at=fail_at), patch.object(files.incoming, '_file_data', side_effect=fault):
                self.assertEqual(await roles.execute(self.sessions, key, command_key, 'copy', body, action, success_status=201),
                                 (503, {'code': 'storage_unavailable'}))
            async with self.sessions() as db:
                self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_notification_files')), 0)
            directory = root / 'telegram-notification-files'
            if directory.exists(): self.assertEqual(list(directory.iterdir()), [])


@unittest.skipUnless(previous.URL, 'set TELEGRAM_STAGE1_TEST_DATABASE_URL to a local synthetic PostgreSQL database')
class ReleaseReconciliation(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = _isolated_setup
    setup_data = stage6.StageSix.setup_data
    enqueue = ReleaseTelegramSafety.enqueue

    async def test_conflicting_late_accept_and_second_accept_requires_duplicate_acknowledgement(self):
        root, key, binding = await self.setup_data()
        op_id = await self.enqueue(root, key, binding)
        class Fake:
            calls = 0
            async def check(self, token, chat): return True
            async def send(self, token, chat, part, attachment):
                self.calls += 1
                return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 0 if self.calls == 1 else 123}}}
        fake = Fake(); runner = _managed_worker(self, root, fake)
        self.assertTrue(await runner.start())
        self.assertTrue(await runner.run_once())
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        part = op['recipients'][0]['parts'][0]
        first = part['attempts'][0]['attempt_id']
        base = {'part_id': part['part_id'], 'binding_id': None, 'attempt_id': first, 'resolution': None,
                'observation_ids': [], 'reason': 'synthetic operator review', 'expected_revision': op['revision']}
        async def decide(body):
            async def action(db): return await operations.resolve(db, root, op_id, body, 'operator')
            return await roles.execute(self.sessions, key, str(uuid4()), 'POST:resolve', body, action)
        status, response = await decide({**base, 'action': 'confirm_rejected'})
        self.assertEqual(status, 200)
        retry = {**base, 'action': 'retry_rejected', 'attempt_id': None, 'expected_revision': response['operation']['revision']}
        status, response = await decide(retry)
        self.assertEqual(status, 200)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
            await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
        self.assertTrue(await runner.run_once())
        observed = await worker.observe_late(self.sessions, first, 'accepted', '124')
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        resolution = {**base, 'action': 'resolve_late_conflict', 'resolution': 'confirm_sent',
                      'observation_ids': [observed['observation_id']], 'expected_revision': op['revision']}
        bad = {**resolution, 'observation_ids': [str(uuid4())]}
        self.assertEqual(await decide(bad), (409, {'code': 'revision_conflict'}))
        status, response = await decide(resolution)
        self.assertEqual(status, 200)
        part = response['operation']['recipients'][0]['parts'][0]
        self.assertEqual(part['duplicate_risk'], 'unresolved')
        self.assertEqual(response['operation']['status'], 'unknown')
        ack = {**base, 'action': 'acknowledge_duplicate', 'attempt_id': None,
               'expected_revision': response['operation']['revision']}
        status, response = await decide(ack)
        self.assertEqual(status, 200)
        self.assertEqual(response['operation']['status'], 'completed')
        self.assertEqual(response['operation']['recipients'][0]['parts'][0]['duplicate_risk'], 'acknowledged')
        self.assertEqual(fake.calls, 2)
        await runner.stop()

    async def test_unknown_429_without_representable_deadline_never_retries(self):
        root, key, binding = await self.setup_data()
        op_id = await self.enqueue(root, key, binding)
        class Fake:
            calls = 0
            async def check(self, token, chat): return True
            async def send(self, token, chat, part, attachment):
                self.calls += 1
                return {'trusted': True, 'body': {'ok': False, 'error_code': 429, 'parameters': {'retry_after': 10**30}}}
        fake = Fake(); runner = _managed_worker(self, root, fake)
        self.assertTrue(await runner.start())
        self.assertTrue(await runner.run_once())
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        attempt = op['recipients'][0]['parts'][0]['attempts'][0]
        self.assertEqual(attempt['state'], 'rejected')
        self.assertEqual(attempt['reason_code'], 'rate_limited')
        self.assertEqual(op['recipients'][0]['parts'][0]['pause_reason'], 'rate_limit')
        self.assertIsNone(attempt['next_attempt_at'])
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at='-infinity'"))
            await db.execute(text("UPDATE telegram_delivery_chat_rate SET next_at='-infinity'"))
        self.assertFalse(await runner.run_once())
        self.assertEqual(fake.calls, 1)
        await runner.stop()


@unittest.skipUnless(previous.URL, 'set TELEGRAM_STAGE1_TEST_DATABASE_URL to a local synthetic PostgreSQL database')
class ReleaseAdmissionRaces(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = _isolated_setup
    setup_data = stage6.StageSix.setup_data
    enqueue = ReleaseTelegramSafety.enqueue

    async def test_cleanup_releases_waiting_task_before_worker_lock(self):
        from types import SimpleNamespace
        root, key, binding = await self.setup_data()
        await self.enqueue(root, key, binding)
        entered, release = asyncio.Event(), asyncio.Event()
        class Fake:
            async def check(self, token, chat): entered.set(); await release.wait(); return True
            async def send(self, *args): return {'trusted': True, 'body': {'ok': True, 'result': {'message_id': 1}}}
        cleanups = []
        case = SimpleNamespace(engine=self.engine, addAsyncCleanup=lambda fn: cleanups.append(fn))
        first = _managed_worker(case, root, Fake())
        self.assertTrue(await first.start())
        task = _managed_task(case, first.run_once(), release)
        await asyncio.wait_for(entered.wait(), 5)
        # Simulate unittest cleanup after an assertion while preflight is waiting.
        for cleanup in reversed(cleanups):
            await cleanup()
        self.assertTrue(task.done())
        self.assertIsNone(first.connection)
        second = _managed_worker(self, root, None)
        self.assertTrue(await second.start())
        await second.stop()

    async def test_migration_during_preflight_blocks_send_and_preserves_old_snapshot(self):
        root, key, binding = await self.setup_data()
        op_id = await self.enqueue(root, key, binding)
        entered, release = asyncio.Event(), asyncio.Event()
        class Fake:
            sends = 0
            async def check(self, token, chat): entered.set(); await release.wait(); return True
            async def send(self, *args): self.sends += 1; return {}
        fake = Fake(); runner = _managed_worker(self, root, fake)
        self.assertTrue(await runner.start())
        task = _managed_task(self, runner.run_once(), release)
        await asyncio.wait_for(entered.wait(), 5)
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        attempt = op['recipients'][0]['parts'][0]['attempts'][0]['attempt_id']
        async with self.sessions.begin() as db:
            await operations.lock_addresses(db, {'-55', '-66'})
            await db.execute(text('''INSERT INTO telegram_delivery_chat_migrations(old_chat_id,new_chat_id,conflict,operation_id,attempt_id)
                VALUES ('-55','-66',FALSE,CAST(:op AS uuid),CAST(:attempt AS uuid))'''), {'op': op_id, 'attempt': attempt})
        release.set()
        self.assertFalse(await task)
        self.assertEqual(fake.sends, 0)
        current = (await operations.get(self.sessions, operation_id=op_id))['operation']
        self.assertEqual(current['recipients'][0]['telegram_chat_id'], '-55')
        self.assertEqual(current['recipients'][0]['parts'][0]['pause_reason'], 'chat_migrated')
        self.assertEqual(current['recipients'][0]['parts'][0]['attempts'][0]['state'], 'pending')
        await runner.stop()

    async def test_rate_limit_changed_during_preflight_blocks_admission(self):
        root, key, binding = await self.setup_data()
        op_id = await self.enqueue(root, key, binding)
        entered, release = asyncio.Event(), asyncio.Event()
        class Fake:
            sends = 0
            async def check(self, token, chat): entered.set(); await release.wait(); return True
            async def send(self, *args): self.sends += 1; return {}
        fake = Fake(); runner = _managed_worker(self, root, fake)
        self.assertTrue(await runner.start())
        task = _managed_task(self, runner.run_once(), release)
        await asyncio.wait_for(entered.wait(), 5)
        async with self.sessions.begin() as db:
            await db.execute(text("UPDATE telegram_delivery_rate SET next_at=clock_timestamp()+interval '1 hour'"))
        release.set()
        self.assertFalse(await task)
        self.assertEqual(fake.sends, 0)
        current = (await operations.get(self.sessions, operation_id=op_id))['operation']
        self.assertEqual(current['recipients'][0]['parts'][0]['attempts'][0]['state'], 'pending')
        await runner.stop()


@unittest.skipUnless(previous.URL, 'set TELEGRAM_STAGE1_TEST_DATABASE_URL to a local synthetic PostgreSQL database')
class ReleaseMigrationReview(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = _isolated_setup
    setup_data = stage6.StageSix.setup_data
    enqueue = ReleaseTelegramSafety.enqueue

    async def test_review_clears_pause_only_on_new_address_and_records_operator(self):
        import json
        root, key, binding = await self.setup_data()
        op_id = await self.enqueue(root, key, binding)
        operation = (await operations.get(self.sessions, operation_id=op_id))['operation']
        recipient = operation['recipients'][0]
        recipient['telegram_chat_id'] = '-66'
        recipient['parts'][0]['pause_reason'] = 'chat_migrated'
        recipient['pause_reason'] = 'chat_migrated'
        attempt_id = recipient['parts'][0]['attempts'][0]['attempt_id']
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE telegram_operations SET snapshot=CAST(:data AS jsonb) WHERE operation_id=CAST(:id AS uuid)'),
                             {'id': op_id, 'data': json.dumps(operation)})
            await db.execute(text("UPDATE telegram_delivery_queue SET telegram_chat_id='-66' WHERE operation_id=CAST(:id AS uuid)"), {'id': op_id})
            await db.execute(text('''INSERT INTO telegram_delivery_chat_migrations(old_chat_id,new_chat_id,conflict,operation_id,attempt_id)
                VALUES ('-55','-66',TRUE,CAST(:id AS uuid),CAST(:attempt AS uuid))'''), {'id': op_id, 'attempt': attempt_id})
        review = await operations.get_migration_review(self.sessions, '-55')
        async with self.sessions.begin() as db:
            result = await operations.confirm_migration_review(db, '-55', {'expected_revision': review['revision'], 'reason': 'manual synthetic review'}, 'employee')
        self.assertFalse(result['conflict'])
        self.assertEqual(result['decisions'][0]['actor_id'], 'employee')
        updated = (await operations.get(self.sessions, operation_id=op_id))['operation']
        self.assertIsNone(updated['recipients'][0]['parts'][0]['pause_reason'])
        self.assertNotEqual(updated['revision'], operation['revision'])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_delivery_chat_migrations')), 1)

    async def test_confirm_without_conflict_or_with_invalid_revision_is_rejected(self):
        root, key, binding = await self.setup_data()
        op_id = await self.enqueue(root, key, binding)
        op = (await operations.get(self.sessions, operation_id=op_id))['operation']
        attempt_id = op['recipients'][0]['parts'][0]['attempts'][0]['attempt_id']
        async with self.sessions.begin() as db:
            await db.execute(text('''INSERT INTO telegram_delivery_chat_migrations(old_chat_id,new_chat_id,conflict,operation_id,attempt_id)
                VALUES ('-55','-66',FALSE,CAST(:id AS uuid),CAST(:attempt AS uuid))'''), {'id': op_id, 'attempt': attempt_id})
        review = await operations.get_migration_review(self.sessions, '-55')
        for payload, expected in [({'expected_revision': review['revision'], 'reason': 'checked'}, 'operation_blocked'),
                                  ({'expected_revision': '0' * 64, 'reason': 'checked'}, 'revision_conflict'),
                                  ({'expected_revision': 'bad', 'reason': 'checked'}, 'invalid_request')]:
            with self.subTest(expected=expected), self.assertRaises(telegram.TelegramError) as error:
                async with self.sessions.begin() as db:
                    await operations.confirm_migration_review(db, '-55', payload, 'employee')
            self.assertEqual(error.exception.code, expected)


@unittest.skipUnless(previous.URL, 'set TELEGRAM_STAGE1_TEST_DATABASE_URL to a local synthetic PostgreSQL database')
class ReleasePreviewGuards(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = _isolated_setup
    setup_data = stage6.StageSix.setup_data

    async def test_send_rejects_empty_excluded_stale_and_missing_previews(self):
        root, key, binding = await self.setup_data()
        async def create(saved, *, revision=None, preview_id=None):
            payload = {'preview_id': preview_id or saved['preview_id'], 'expected_revision': revision or saved['revision']}
            command_key = str(uuid4())
            async def action(db): return await operations.create(db, root, command_key, payload)
            return await roles.execute(self.sessions, key, command_key, 'POST:send', payload, action, success_status=202)
        base = {'text': 'hello', 'file_ids': [], 'delivery_mode': 'separate', 'caption_file_id': None}
        empty = await preview.preview(self.sessions, root, {**base, 'binding_ids': [str(uuid4())]})
        self.assertEqual(await create(empty), (422, {'code': 'no_recipients'}))
        excluded = await preview.preview(self.sessions, root, {**base, 'binding_ids': [binding, str(uuid4())]})
        self.assertEqual(await create(excluded), (409, {'code': 'snapshot_stale'}))
        valid = await preview.preview(self.sessions, root, {**base, 'binding_ids': [binding]})
        self.assertEqual(await create(valid, revision=str(uuid4())), (409, {'code': 'snapshot_stale'}))
        self.assertEqual(await create(valid, preview_id=str(uuid4())), (404, {'code': 'not_found'}))
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_operations')), 0)

    async def test_send_rejects_unavailable_or_changed_private_snapshot(self):
        from unittest.mock import AsyncMock
        root, key, binding = await self.setup_data()
        upload_key = str(uuid4())
        async def upload(db): return await files.save_bytes(db, root, upload_key, 'fake.txt', 'text/plain', b'fake')
        saved_file = (await roles.execute(self.sessions, key, upload_key, 'upload', {}, upload, success_status=201))[1]['file']
        saved = await preview.preview(self.sessions, root, {'binding_ids': [binding], 'text': '', 'file_ids': [saved_file['file_id']],
            'delivery_mode': 'separate', 'caption_file_id': None})
        payload = {'preview_id': saved['preview_id'], 'expected_revision': saved['revision']}
        for result, code in [(telegram.TelegramError(503, 'storage_unavailable'), 'storage_unavailable'),
                             (telegram.TelegramError(404, 'not_found'), 'snapshot_stale'),
                             ({**saved_file, 'state': 'corrupt'}, 'snapshot_stale')]:
            key_id = str(uuid4())
            async def action(db): return await operations.create(db, root, key_id, payload)
            fake = AsyncMock(side_effect=result) if isinstance(result, Exception) else AsyncMock(return_value=result)
            with self.subTest(code=code), patch.object(files, 'lookup', fake):
                status, response = await roles.execute(self.sessions, key, key_id, 'POST:send', payload, action, success_status=202)
            self.assertEqual(response['code'], code)
            self.assertEqual(status, 503 if code == 'storage_unavailable' else 409)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_operations')), 0)


@unittest.skipUnless(previous.URL, 'set TELEGRAM_STAGE1_TEST_DATABASE_URL to a local synthetic PostgreSQL database')
class ReleaseCardSource(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = _isolated_setup
    setup_data = stage6.StageSix.setup_data

    async def test_manual_offer_creates_card_and_replays_without_duplicate_source(self):
        import platform_pg_manual_offer
        import web_core
        root, _, _ = await self.setup_data()
        day = '2020-01-01'
        body = {'operation_id': 'release_manual_synthetic', 'date': day, 'chat_id': 1,
                'offer_type': 'company', 'company': {'id': None, 'name': 'Synthetic company', 'inn': '7601001509'},
                'company_vat': 'Без НДС', 'source_text': 'Synthetic original', 'source_rate': '10,50', 'markup': '2.00',
                'fields': {'subject': 'стройматериалы', 'final_rate': '12,75', 'delivery': 'Через день',
                           'bik': '044525225', 'account': '40702810000000000000'},
                'vat_condition': 'НДС 10%', 'groups': web_core.product_groups()[:1], 'color': 'green',
                'comment': 'synthetic', 'invoice': None}
        saved = []
        async with self.sessions.begin() as db:
            await db.execute(text("SELECT setval(pg_get_serial_sequence('messages','id'), (SELECT max(id) FROM messages))"))
            await db.execute(text("SELECT setval(pg_get_serial_sequence('companies','id'), (SELECT max(id) FROM companies))"))
            await db.execute(text("SELECT setval(pg_get_serial_sequence('offers','id'), (SELECT max(id) FROM offers))"))
            await db.execute(text("SELECT setval(pg_get_serial_sequence('terms','id'), (SELECT max(id) FROM terms))"))
            created = await platform_pg_manual_offer.create(db, root, body, saved)
        self.assertFalse(created['duplicate'])
        self.assertEqual(created['item']['final_rate'], '12.75')
        async with self.sessions.begin() as db:
            replay = await platform_pg_manual_offer.create(db, root, body, [])
        self.assertTrue(replay['duplicate'])
        self.assertEqual(replay['message_id'], created['message_id'])
        changed = {**body, 'source_text': 'different'}
        with self.assertRaises(ValueError):
            async with self.sessions.begin() as db:
                await platform_pg_manual_offer.create(db, root, changed, [])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM operations WHERE key=:key"),
                {'key': 'web_manual_offer:' + body['operation_id']}), 1)

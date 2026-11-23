"""Backup includes recoverable staged source blobs and published attachments."""
from contextlib import closing
import base64
from hashlib import sha256

from sqlalchemy import text

import platform_pg_agent_operations as operations
import platform_pg_backup as backup
import platform_pg_migrate as migrate
import platform_pg_sources_v1 as sources
from tests.test_pg_sources_v1 import sample
from tests.test_platform_pg_backup import PostgreSQLBackup


class SourceBackup(PostgreSQLBackup):
    async def test_source_blob_survives_server_backup_and_restore(self):
        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        source = self.root / 'source-blob'
        source.mkdir()
        async def execute(command, payload, key):
            return await operations.execute(sessions, command, payload, key, source_root=source)
        chat = await execute('chat', {'name': 'Synthetic backup', 'platform': 'telegram'}, 'backupchat0000001')
        event = sample()
        event['mapping']['chat_id'] = chat['chat_id']
        observation = event['observation']
        await execute('source-mapping-set', {'schema_version': 1,
            'archive_namespace': observation['archive_namespace'], 'telegram_chat_id': observation['telegram_chat_id'],
            'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'synthetic'}, 'backupmapping0001')
        registration = await execute('source-event-register', event, 'backupregister001')
        raw = b'synthetic source attachment'
        attachment = event['event']['attachments'][0]['attachment_version_id']
        staged = await execute('source-file-stage', {'schema_version': 1, 'attachment_version_id': attachment,
            'source_version_id': registration['source_version_id'], 'name': 'test.pdf', 'size': len(raw),
            'sha256': sha256(raw).hexdigest(), 'data': base64.b64encode(raw).decode()}, 'backupstage000001')
        stage_backup = self.root / 'stage-backup'
        await backup.backup(sessions, url, source, stage_backup)
        published = await execute('source-file-publish', {'schema_version': 1, 'attachment_version_id': attachment,
            'source_version_id': registration['source_version_id'], 'blob_id': staged['blob_id'],
            'expected_sha256': staged['sha256']}, 'backuppublish0001')
        archive = self.root / 'server-backup'
        await backup.backup(sessions, url, source, archive)
        dest_url, _, dest_sessions = await self._database()
        dest = self.root / 'server-restore'
        await backup.restore(dest_sessions, dest_url, archive, dest)
        async with dest_sessions() as session:
            read = await sources.file_read(session, dest, {'schema_version': 1, 'attachment_version_id': attachment})
            self.assertEqual(base64.b64decode(read['data']), raw)
            self.assertEqual(await session.scalar(text('SELECT count(*) FROM s1_source_blob')), 1)
            self.assertEqual(published['attachment_version_id'], attachment)
        stage_dest_url, _, stage_dest_sessions = await self._database()
        stage_dest = self.root / 'stage-restore'
        await backup.restore(stage_dest_sessions, stage_dest_url, stage_backup, stage_dest)
        replay = await operations.execute(stage_dest_sessions, 'source-file-stage',
            {'schema_version': 1, 'attachment_version_id': attachment,
             'source_version_id': registration['source_version_id'], 'name': 'test.pdf', 'size': len(raw),
             'sha256': sha256(raw).hexdigest(), 'data': base64.b64encode(raw).decode()},
            'backupstage000001', source_root=stage_dest)
        self.assertEqual(replay, staged)
        await operations.execute(stage_dest_sessions, 'source-file-publish',
            {'schema_version': 1, 'attachment_version_id': attachment, 'source_version_id': registration['source_version_id'],
             'blob_id': replay['blob_id'], 'expected_sha256': replay['sha256']},
            'backuppublish0001', source_root=stage_dest)
        async with stage_dest_sessions() as session:
            read = await sources.file_read(session, stage_dest, {'schema_version': 1, 'attachment_version_id': attachment})
            self.assertEqual(base64.b64decode(read['data']), raw)

    async def test_restored_server_before_operation_keeps_local_barrier(self):
        from pathlib import Path
        from types import SimpleNamespace
        from uuid import uuid4

        from local_analysis import backup as local_backup
        from local_analysis.store import Fault, LocalStore
        from local_analysis.submission import AgentTarget, StepJournal
        from local_analysis.submission_service import SubmissionService
        import json
        import sqlite3

        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        source = self.root / 'server-original'
        source.mkdir()
        old_backup = self.root / 'server-before-write'
        await backup.backup(sessions, url, source, old_backup)
        async with sessions() as session:
            instance = str(await session.scalar(text('SELECT instance_ref FROM platform_instance')))

        archive = self.root / 'collector'
        archive.mkdir()
        (archive / 'synthetic').write_text('request', encoding='utf-8')
        state = self.root / 'local-state.sqlite'
        store = LocalStore(state, SimpleNamespace(root=archive, namespace=str(uuid4())))
        ledger = self.root / 'collector-ledger.sqlite'
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute('CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT)')
            db.execute('INSERT INTO metadata VALUES (?,?)', ('archive_path', str(archive)))
        target = AgentTarget('https://synthetic.invalid', instance, 'a' * 48)
        service = SubmissionService(store, target)
        journal = StepJournal(store)
        step = journal.prepare('submission', 'position', 'position', target, 'position-confirm', {'schema_version': 3})
        async with sessions.begin() as session:
            await session.execute(text('INSERT INTO operations(key,payload_hash,result) VALUES (:key,:hash,:result)'),
                                  {'key': 'agent:' + step.key, 'hash': step.body_sha256, 'result': '{"saved":true}'})
        journal._transition(step, 'confirmed', response={'saved': True})
        with store.transaction() as db:
            db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', ('snapshot', 'task', '{}'))
            db.execute('INSERT INTO submissions VALUES (?,?,?,?,?,?)',
                       ('submission', 'snapshot', 'completed', '[]',
                        json.dumps([{'position_id': 'position', 'state': 'saved'}]), 'approval'))
            db.execute('INSERT INTO drafts VALUES (?,?,?)', ('task', 'position', json.dumps({'status': 'saved'})))
        local_backup.backup(archive, state, ledger, self.root / 'local-backup')
        local_backup.restore(self.root / 'local-backup', self.root / 'local-restore')
        dest_url, _, dest_sessions = await self._database()
        restored_server_root = self.root / 'server-restore'
        await backup.restore(dest_sessions, dest_url, old_backup, restored_server_root)
        async with dest_sessions() as session:
            self.assertEqual(str(await session.scalar(text('SELECT instance_ref FROM platform_instance'))), instance)
            self.assertIsNone(await session.scalar(text('SELECT key FROM operations WHERE key=:key'), {'key': 'agent:' + step.key}))
        restored_root = self.root / 'local-restore'
        restored = LocalStore(restored_root / 'state.sqlite',
                              SimpleNamespace(root=restored_root / 'archive', namespace=store.archive.namespace))
        restored_service = SubmissionService(restored, target)
        with restored.transaction() as db:
            self.assertEqual(db.execute("SELECT value FROM metadata WHERE key='restore_barrier'").fetchone()[0], 'required')
            self.assertEqual(db.execute('SELECT state FROM submissions').fetchone()[0], 'unknown')
            with self.assertRaises(Fault):
                restored_service.queue(db, restored, {}, key='new-write')
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            local_backup.acknowledge(restored_root / 'state.sqlite')

    async def test_server_only_rollback_two_backup_epochs_preserve_committed_evidence(self):
        import asyncio
        import json
        from pathlib import Path
        from types import SimpleNamespace
        from uuid import uuid4

        from local_analysis import backup as local_backup
        from local_analysis.store import LocalStore
        from local_analysis.submission import AgentTarget, StepJournal, canonical

        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        source = self.root / 'original-server'
        source.mkdir()
        before = self.root / 'before'
        after = self.root / 'after'
        await backup.backup(sessions, url, source, before)
        async with sessions() as db:
            instance = str(await db.scalar(text('SELECT instance_ref FROM platform_instance')))

        archive = self.root / 'archive'
        archive.mkdir()
        local = LocalStore(self.root / 'state.sqlite', SimpleNamespace(root=archive, namespace=str(uuid4())))
        remote = AgentTarget('https://synthetic.invalid', instance, 'a' * 48)
        from local_analysis.submission_service import SubmissionService
        SubmissionService(local, remote)
        journal = StepJournal(local)
        submission, position = str(uuid4()), str(uuid4())
        step = journal.prepare(submission, position, 'position', remote, 'position-confirm', {'schema_version': 3})
        server_response = {'saved': True}
        async with sessions.begin() as db:
            await db.execute(text('INSERT INTO operations(key,payload_hash,result) VALUES (:key,:hash,:result)'),
                             {'key': 'agent:' + step.key, 'hash': step.body_sha256, 'result': json.dumps(server_response)})
        journal._transition(step, 'confirmed', response=server_response)
        with local.transaction() as db:
            db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)', ('snapshot', 'task', '{}'))
            db.execute('INSERT INTO submissions VALUES (?,?,?,?,?,?)', ('submission', 'snapshot', 'completed', '[]',
                json.dumps([{'position_id': position, 'state': 'saved'}]), 'approval'))
            db.execute('INSERT INTO drafts VALUES (?,?,?)', ('task', position, json.dumps({'status': 'saved'})))
        await backup.backup(sessions, url, source, after)
        local_backup.mark_server_restored(local.path)
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            local_backup.acknowledge(local.path)

        before_url, _, before_sessions = await self._database()
        after_url, _, after_sessions = await self._database()
        await backup.restore(before_sessions, before_url, before, self.root / 'before-root')
        await backup.restore(after_sessions, after_url, after, self.root / 'after-root')
        loop = asyncio.get_running_loop()
        selected = {'sessions': before_sessions}
        calls = []

        async def read_status(key):
            async with selected['sessions']() as db:
                row = (await db.execute(text('SELECT payload_hash,result FROM operations WHERE key=:key'),
                                        {'key': 'agent:' + key})).mappings().first()
            if not row:
                return {'found': False}
            return {'found': True, 'payload_hash': row['payload_hash'], 'result': json.loads(row['result'])}

        def transport(mode, body, key):
            request = json.loads(body)
            calls.append(request['command'])
            if request['command'] == 'capabilities':
                return 200, canonical({'schema_version': 3, 'instance_ref': instance,
                                       'commands': [{'command': 'position-confirm', 'versions': [3]}]})
            self.assertEqual(request['command'], 'operation-status')
            result = asyncio.run_coroutine_threadsafe(read_status(request['payload']['idempotency_key']), loop).result()
            return 200, canonical(result)

        remote._transport = transport
        missing = await asyncio.to_thread(journal.verify_confirmed, step.id, remote, lambda value: value == server_response)
        self.assertEqual(missing.state, 'unknown')
        self.assertEqual(missing.response, server_response)
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            local_backup.acknowledge(local.path)
        selected['sessions'] = after_sessions
        recovered = await asyncio.to_thread(journal.reconcile, step.id, remote, lambda value: value == server_response)
        self.assertEqual(recovered.state, 'confirmed')
        self.assertEqual(recovered.response, server_response)
        self.assertEqual(calls.count('operation-status'), 2)
        self.assertNotIn('position-confirm', calls)
        with local.connect() as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone())

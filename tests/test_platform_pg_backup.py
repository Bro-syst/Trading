import json
import hashlib
import os
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url

import platform_database
import platform_pg_backup as backup
import platform_pg_documents as documents
import platform_pg_migrate as migrate
import trading as t


@unittest.skipUnless(os.environ.get('PG_BACKUP_TEST_URL'), 'Set a disposable local PostgreSQL cluster URL')
class PostgreSQLBackup(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.url = make_url(os.environ['PG_BACKUP_TEST_URL'])
        self.admin, _ = platform_database.create_database(self.url)
        self.addAsyncCleanup(self.admin.dispose)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    async def _database(self):
        name = 'test_backup_' + uuid4().hex
        async with self.admin.connect() as conn:
            await conn.execution_options(isolation_level='AUTOCOMMIT')
            await conn.exec_driver_sql(f'CREATE DATABASE {name}')

        async def drop():
            async with self.admin.connect() as conn:
                await conn.execution_options(isolation_level='AUTOCOMMIT')
                await conn.exec_driver_sql(f'DROP DATABASE {name} WITH (FORCE)')
        self.addAsyncCleanup(drop)
        url = self.url.set(database=name)
        engine, session = platform_database.create_database(url)
        self.addAsyncCleanup(engine.dispose)
        return url, engine, session

    async def test_telegram_key_backup_restore_and_replay(self):
        import platform_pg_telegram as telegram
        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        key_path = self.root / 'hmac.key'
        key_path.write_bytes(b'k' * 32)
        key_path.chmod(0o600)
        source = self.root / 'telegram-files'
        source.mkdir()
        async def fake(_):
            return {'bot_id': '42', 'username': 'fake_bot', 'display_name': 'Fake'}
        with patch.dict(os.environ, {'TRADING_TELEGRAM_HMAC_KEY_FILE': str(key_path)}):
            key = telegram.load_key()
            await telegram.initialize_verifier(sessions, key)
            initial = await telegram.status(sessions, False)
            payload = {'action': 'connect', 'token': 'fake:backup', 'expected_revision': initial['bot_settings_revision']}
            command_key = str(uuid4())
            original = await telegram.command(sessions, key, command_key, 'bot', payload, fake)
            pending_key, owner = str(uuid4()), str(uuid4())
            pending_payload = {'action': 'disconnect', 'expected_revision': original[1]['bot_settings_revision']}
            async with sessions.begin() as db:
                await db.execute(text("""INSERT INTO telegram_commands (key, route, body_mac, owner, generation, status, recovery_allowed)
                    VALUES (CAST(:key AS uuid), 'bot', :mac, CAST(:owner AS uuid), 1, 'pending', true)"""),
                    {'key': pending_key, 'owner': owner, 'mac': telegram.body_mac(key, 'bot', pending_payload)})
            archive = self.root / 'telegram-backup'
            await backup.backup(sessions, url, source, archive)
            self.assertEqual((archive / 'telegram-hmac.key').stat().st_mode & 0o777, 0o600)
            dst_url, _, dst_sessions = await self._database()
            key_path.write_bytes(b'w' * 32)
            with self.assertRaisesRegex(ValueError, 'does not match'):
                await backup.restore(dst_sessions, dst_url, archive, self.root / 'bad-restore')
            key_path.write_bytes(key)
            bad_url, _, bad_sessions = await self._database()
            manifest_path = archive / 'manifest.json'
            original_manifest = manifest_path.read_text()
            manifest = json.loads(original_manifest)
            del manifest['telegram_key_verifier']
            manifest_path.write_text(json.dumps(manifest))
            failed_destination = self.root / 'unpublished'
            with self.assertRaisesRegex(RuntimeError, 'Keep the target database offline') as failure:
                await backup.restore(bad_sessions, bad_url, archive, failed_destination)
            self.assertEqual(str(failure.exception.__cause__), 'Telegram verifier differs from backup')
            self.assertFalse(failed_destination.exists())
            manifest_path.write_text(original_manifest)
            with self.assertRaisesRegex(ValueError, 'new empty database'):
                await backup.restore(bad_sessions, bad_url, archive, failed_destination)
            await backup.restore(dst_sessions, dst_url, archive, self.root / 'good-restore')
            async def forbidden(_):
                self.fail('replay must not call getMe')
            self.assertEqual(await telegram.command(dst_sessions, key, command_key, 'bot', payload, forbidden), original)
            self.assertNotEqual((await telegram.status(dst_sessions, False))['bot_settings_revision'], original[1]['bot_settings_revision'])
            with self.assertRaises(telegram.TelegramError) as error:
                await telegram.command(dst_sessions, key, pending_key, 'bot', pending_payload, forbidden)
            self.assertEqual(error.exception.code, 'operation_blocked')
            stale = {'action': 'disconnect', 'expected_revision': initial['bot_settings_revision']}
            self.assertEqual(await telegram.command(dst_sessions, key, str(uuid4()), 'bot', stale, forbidden),
                             (409, {'code': 'revision_conflict'}))

    async def test_role_and_binding_history_restore_with_fresh_revisions(self):
        import json
        import platform_pg_telegram as telegram
        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        key_path = self.root / 'role-hmac.key'
        key_path.write_bytes(b'k' * 32)
        key_path.chmod(0o600)
        namespace, binding_id = str(uuid4()), str(uuid4())
        provenance = {'identity': 'confirmed', 'archive_namespace': namespace, 'observer_bot_id': '42',
                      'run_id': str(uuid4()), 'observation_id': str(uuid4()), 'confirmed_at': '2026-11-23T12:00:00+00:00'}
        async with sessions.begin() as db:
            await db.execute(text("INSERT INTO chats(id,name,recipient,source,source_basis) VALUES (1,'Fake',1,true,'user')"))
            await db.execute(text("""INSERT INTO telegram_bindings
                (binding_id,archive_namespace,telegram_chat_id,bot_id,lifecycle,internal_chat_id,linked_at,chat_type,provenance)
                VALUES (CAST(:id AS uuid),CAST(:namespace AS uuid),'-1','42','active',1,now(),'group',CAST(:provenance AS jsonb))"""),
                {'id': binding_id, 'namespace': namespace, 'provenance': json.dumps(provenance)})
            await db.execute(text("""INSERT INTO telegram_binding_links(binding_id,internal_chat_id,linked_at,unlinked_at,reason)
                VALUES (CAST(:id AS uuid),1,now()-interval '1 hour',now(),'old association')"""), {'id': binding_id})
            await db.execute(text('INSERT INTO telegram_route_recipients(source_id,recipient_id) VALUES (1,1)'))
            before_roles = await db.scalar(text('SELECT roles_revision FROM chats WHERE id=1'))
            before_route = await db.scalar(text('SELECT route_revision FROM chats WHERE id=1'))
            before_binding = await db.scalar(text('SELECT revision FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid)'), {'id': binding_id})
        with patch.dict(os.environ, {'TRADING_TELEGRAM_HMAC_KEY_FILE': str(key_path)}):
            await telegram.initialize_verifier(sessions, telegram.load_key())
            backup_path = self.root / 'roles-backup'
            await backup.backup(sessions, url, self.root, backup_path)
            dst_url, _, dst_sessions = await self._database()
            await backup.restore(dst_sessions, dst_url, backup_path, self.root / 'roles-restored')
            async with dst_sessions() as db:
                row = (await db.execute(text('SELECT source,source_basis,recipient,roles_revision,route_revision FROM chats WHERE id=1'))).mappings().one()
                restored = (await db.execute(text('SELECT revision,provenance,internal_chat_id FROM telegram_bindings WHERE binding_id=CAST(:id AS uuid)'), {'id': binding_id})).mappings().one()
                self.assertEqual((row['source'], row['source_basis'], row['recipient']), (True, 'user', 1))
                self.assertNotEqual(row['roles_revision'], before_roles)
                self.assertNotEqual(row['route_revision'], before_route)
                self.assertEqual(await db.scalar(text('SELECT recipient_id FROM telegram_route_recipients WHERE source_id=1')), 1)
                self.assertNotEqual(restored['revision'], before_binding)
                self.assertEqual(restored['provenance'], provenance)
                self.assertEqual(restored['internal_chat_id'], 1)
                self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_binding_links')), 1)

    async def test_collector_restore_pauses_even_after_later_webhook_change(self):
        import base64
        import importlib.util
        import json
        import platform_pg_telegram as telegram
        module_path = Path(__file__).resolve().parents[1] / 'telegram-collector' / 'managed_webhook.py'
        spec = importlib.util.spec_from_file_location('test_managed_webhook_backup', module_path)
        managed = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(managed)
        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        source = self.root / 'collector-test-files'
        source.mkdir()
        archive_root = self.root / 'collector-archive'
        archive_root.mkdir()
        def private(name, data):
            path = self.root / name
            path.write_bytes(data)
            path.chmod(0o600)
            return str(path)
        secret_one = base64.urlsafe_b64encode(b'a' * 32).rstrip(b'=')
        secret_two = base64.urlsafe_b64encode(b'b' * 32).rstrip(b'=')
        key_path = private('collector-hmac', b'k' * 32)
        token_path = private('collector-token', b'42:fake')
        secret_path = private('collector-secret', secret_one)
        registry_path = private('collector-registry', b'{"version":1,"bots":{}}')
        guard_path = private('collector-guard', b'{"version":1,"restore_review":false}')
        namespace = str(uuid4())
        config = {'bot_id': '42', 'endpoint': 'https://example.invalid/telegram', 'allowed_updates': ['message'],
                  'token_file': token_path, 'secret_file': secret_path, 'registry': registry_path,
                  'restore_guard': guard_path, 'lock': registry_path + '.lock',
                  'archive_namespace': namespace, 'archive_root': str(archive_root)}
        config_path = private('collector-config', json.dumps(config).encode())
        archives_path = private('archive-registry', json.dumps({'version': 1, 'archives': [
            {'archive_namespace': namespace, 'root': str(archive_root), 'label': 'test', 'role': 'active'}]}).encode())
        def fake(_, method, __):
            return {'id': 42, 'is_bot': True} if method == 'getMe' else True
        env = {'TRADING_TELEGRAM_HMAC_KEY_FILE': key_path, 'TRADING_TELEGRAM_COLLECTOR_CONFIG': config_path,
               'TRADING_TELEGRAM_ARCHIVE_REGISTRY': archives_path}
        with patch.dict(os.environ, env):
            await telegram.initialize_verifier(sessions, telegram.load_key())
            managed.apply(config, fake)
            backup_path = self.root / 'collector-backup'
            await backup.backup(sessions, url, source, backup_path)
            self.assertEqual((backup_path / 'collector-secret').stat().st_mode & 0o777, 0o600)
            saved = (backup_path / 'collector-registry').read_bytes()
            Path(secret_path).write_bytes(secret_two)
            managed.apply(config, fake)
            later = Path(registry_path).read_bytes()
            self.assertNotEqual(saved, later)
            Path(secret_path).write_bytes(secret_one)
            dst_url, _, dst_sessions = await self._database()
            with patch.dict(os.environ, {'TRADING_TELEGRAM_COLLECTOR_CONFIG': ''}):
                with self.assertRaises(ValueError):
                    await backup.restore(dst_sessions, dst_url, backup_path, self.root / 'collector-no-config')
            backed_up_secret = backup_path / 'collector-secret'
            protected_secret = backed_up_secret.read_bytes()
            backed_up_secret.write_bytes(b'tampered')
            with self.assertRaises(ValueError):
                await backup.restore(dst_sessions, dst_url, backup_path, self.root / 'collector-tampered')
            self.assertFalse(json.loads(Path(guard_path).read_text())['restore_review'])
            backed_up_secret.write_bytes(protected_secret)
            await backup.restore(dst_sessions, dst_url, backup_path, self.root / 'collector-restored')
            self.assertTrue(json.loads(Path(guard_path).read_text())['restore_review'])
            self.assertEqual(Path(registry_path).read_bytes(), later)
            with self.assertRaises(managed.GuardError):
                managed.apply(config, fake)
            with self.assertRaises(managed.GuardError):
                with managed.receive_guard(config):
                    self.fail('restore barrier must block receive')

    async def test_deals_migration_preserves_existing_data(self):
        _, engine, sessions = await self._database()
        with patch.object(migrate, 'MIGRATIONS', migrate.MIGRATIONS[:14]), patch.object(migrate, 'VERSION', 14):
            await migrate.migrate(engine)
        async with sessions.begin() as db:
            await db.execute(text("INSERT INTO chats(name) VALUES ('Existing source')"))
            await db.execute(text("INSERT INTO operations(key,payload_hash,result) VALUES ('old','hash','{}')"))
        await migrate.migrate(engine)
        async with sessions() as db:
            await migrate.check_schema(db)
            self.assertEqual(await db.scalar(text('SELECT name FROM chats')), 'Existing source')
            self.assertEqual(await db.scalar(text('SELECT key FROM operations')), 'old')
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM deals')), 0)

    async def test_deal_document_is_backed_up_and_restored(self):
        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        source = self.root / 'source-deal'
        source.mkdir()
        (source / 'message.txt').write_bytes(b'message')
        (source / 'deal.bin').write_bytes(b'deal attachment')
        async with sessions.begin() as db:
            for sql, params in (
                ("INSERT INTO chats(name) VALUES ('Source')", {}),
                ("INSERT INTO companies(name,inn_status) VALUES ('Company','missing')", {}),
                ("INSERT INTO messages(chat_id,date,version,text,path,sha256,registered_at) VALUES (1,'2026-11-20',1,'message','message.txt',:hash,'2026-11-20')", {'hash': t.sha(b'message')}),
                ("INSERT INTO offers(company_id,message_id) VALUES (1,1)", {}),
                ("INSERT INTO terms(offer_id,data) VALUES (1,'{}')", {}),
                ("INSERT INTO deals(term_id,executor_chat_id,offer,state,status,created_at,updated_at) VALUES (1,1,'{}','{}','created',now(),now())", {}),
                ("INSERT INTO deal_documents(deal_id,name,path,sha256,created_at,actor) VALUES (1,'deal.bin','deal.bin',:hash,now(),'{}')", {'hash': t.sha(b'deal attachment')}),
            ):
                await db.execute(text(sql), params)
        archive = self.root / 'deal-backup'
        orphan_dir = source / 'deal-documents'
        orphan_dir.mkdir()
        orphan = orphan_dir / 'orphan'
        orphan.write_bytes(b'orphan')
        with self.assertRaises(ValueError):
            await backup.backup(sessions, url, source, archive)
        orphan.unlink()
        await backup.backup(sessions, url, source, archive)
        dst_url, _, dst_sessions = await self._database()
        restored = self.root / 'deal-restore'
        extra = archive / 'files' / 'extra'
        extra.write_bytes(b'extra')
        with self.assertRaises(ValueError):
            await backup.restore(dst_sessions, dst_url, archive, restored)
        extra.unlink()
        await backup.restore(dst_sessions, dst_url, archive, restored)
        self.assertEqual((restored / 'deal.bin').read_bytes(), b'deal attachment')
        async with dst_sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM deal_documents')), 1)

    async def test_shared_database_backup_revokes_restored_auth_sessions(self):
        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        async with sessions.begin() as db:
            await db.execute(text("CREATE SCHEMA auth"))
            await db.execute(text("""
                CREATE TABLE auth.auth_sessions (
                    id integer PRIMARY KEY,
                    revoked_at timestamptz,
                    revocation_reason text
                )
            """))
            await db.execute(text("""
                INSERT INTO auth.auth_sessions VALUES
                    (1, NULL, NULL),
                    (2, '2026-11-20', 'logout')
            """))
        archive = self.root / 'combined-backup'
        await backup.backup(sessions, url, self.root, archive)
        dst_url, _, dst_sessions = await self._database()
        result = await backup.restore(dst_sessions, dst_url, archive, self.root / 'combined-restore')
        self.assertEqual(result['revoked_sessions'], 1)
        async with dst_sessions() as db:
            reasons = (await db.scalars(text("""
                SELECT revocation_reason FROM auth.auth_sessions ORDER BY id
            """))).all()
        self.assertEqual(reasons, ['restore', 'logout'])

    async def test_copy_and_restore_revoke_links(self):
        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        source = self.root / 'source'
        source.mkdir()
        files = {'message.txt': b'message', 'source.bin': b'attachment', 'doc.pdf': b'%PDF document',
                 'issue.bin': b'issue'}
        for path, data in files.items():
            (source / path).write_bytes(data)
        async with sessions.begin() as db:
            for sql, params in (
                ("INSERT INTO chats(name) VALUES ('Source')", {}),
                ("INSERT INTO companies(name,inn_status) VALUES ('Company','missing')", {}),
                ("""INSERT INTO messages(chat_id,date,version,text,path,sha256,source_copy_path,source_copy_sha256,registered_at)
                   VALUES (1,'2026-11-20',1,'message','message.txt',:original,'source.bin',:attached,'2026-11-20')""",
                 {'original': t.sha(files['message.txt']), 'attached': t.sha(files['source.bin'])}),
                ('INSERT INTO offers(company_id,message_id) VALUES (1,1)', {}),
                ("INSERT INTO terms(offer_id,data) VALUES (1,'{}')", {}),
                ("""INSERT INTO documents(message_id,company_id,name,path,sha256,status)
                    VALUES (1,1,'Doc','doc.pdf',:digest,'verified')""", {'digest': t.sha(files['doc.pdf'])}),
                ("INSERT INTO document_classification VALUES (1,'company',NULL)", {}),
                ("""INSERT INTO history(entity,entity_id,action,data,at)
                    VALUES ('document_issue',NULL,'open',:data,'2026-11-20')""",
                 {'data': t.canonical({'path': 'issue.bin', 'sha256': t.sha(files['issue.bin'])})}),
            ):
                await db.execute(text(sql), params)
            with patch.dict(os.environ, {'PUBLIC_BASE_URL': 'https://files.example'}):
                links = await documents.set_document_share(db, source, 1, 1, {'selected': True})
            token = links['url'].rsplit('/', 1)[-1]
        archive = self.root / 'backup'
        await backup.backup(sessions, url, source, archive)
        async_args = SimpleNamespace(action='backup', source=source, destination=self.root / 'copy')
        with patch.dict(os.environ, {'DATABASE_URL': url.render_as_string(hide_password=False)}):
            self.assertEqual((await backup._run(async_args))['files'], 4)
        with self.assertRaisesRegex(ValueError, 'destination exists'):
            await backup.backup(sessions, url, source, archive)
        async with sessions() as db:
            self.assertEqual((await documents.public_download(db, source, token))[1], files['doc.pdf'])
        async with sessions.begin() as db:
            await documents.set_document_share(db, source, 1, 1, {'selected': False})
        bad_copy = self.root / 'rejected-copy'
        original_copy = backup.shutil.copyfile

        def change_source(src, dst):
            original_copy(src, dst)
            src.write_bytes(b'changed')
        with patch.object(backup.shutil, 'copyfile', side_effect=change_source):
            with self.assertRaisesRegex(ValueError, 'changed during copy'):
                await backup.backup(sessions, url, source, bad_copy)
        self.assertFalse(bad_copy.exists())

        dst_url, _, dst_sessions = await self._database()
        destination = self.root / 'restored'
        manifest_path = archive / 'manifest.json'
        manifest = manifest_path.read_text()
        manifest_path.write_text('{"schema_version":0,' + manifest[1:])
        with self.assertRaisesRegex(ValueError, 'Duplicate backup manifest key'):
            await backup.restore(dst_sessions, dst_url, archive, destination)
        manifest_path.write_text(manifest)
        dump = archive / 'registry.dump'
        dump_data = dump.read_bytes()
        dump.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'Backup database hash mismatch'):
            await backup.restore(dst_sessions, dst_url, archive, destination)
        dump.write_bytes(dump_data)
        (archive / 'files' / 'doc.pdf').write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError, 'missing or changed'):
            await backup.restore(dst_sessions, dst_url, archive, destination)
        self.assertFalse(destination.exists())
        (archive / 'files' / 'doc.pdf').write_bytes(files['doc.pdf'])
        with patch.object(backup, '_tool', side_effect=ValueError('interrupted')):
            with self.assertRaisesRegex(RuntimeError, 'Keep the target database offline'):
                await backup.restore(dst_sessions, dst_url, archive, destination)
        self.assertFalse(destination.exists())

        restored = await backup.restore(dst_sessions, dst_url, archive, destination)
        self.assertEqual(restored, {'path': str(destination), 'files': 4, 'revoked_links': 1})
        self.assertEqual({path: (destination / path).read_bytes() for path in files}, files)
        async with dst_sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM messages')), 1)
            with self.assertRaisesRegex(ValueError, 'Документ недоступен'):
                await documents.public_download(db, destination, token)
        with self.assertRaisesRegex(ValueError, 'new empty database'):
            await backup.restore(dst_sessions, dst_url, archive, self.root / 'retry')

        interrupted_url, _, interrupted_sessions = await self._database()
        interrupted = self.root / 'interrupted'
        with patch.object(Path, 'rename', side_effect=OSError('interrupted publication')):
            with self.assertRaisesRegex(RuntimeError, 'Keep the target database offline'):
                await backup.restore(interrupted_sessions, interrupted_url, archive, interrupted)
        self.assertFalse(interrupted.exists())
        async with interrupted_sessions() as db:
            self.assertEqual(await db.scalar(text(
                "SELECT action FROM history WHERE entity='document_share' ORDER BY id DESC LIMIT 1"
            )), 'disable')

    async def test_tool_fails_without_leaking_command_environment(self):
        with patch.object(backup.subprocess, 'run', side_effect=OSError('hidden failure')):
            with self.assertRaisesRegex(ValueError, '^Cannot start pg_dump$'):
                backup._tool(self.url, 'pg_dump')
        with patch.object(backup.subprocess, 'run', return_value=subprocess.CompletedProcess([], 4)):
            with self.assertRaisesRegex(ValueError, '^pg_dump failed with status 4$'):
                backup._tool(self.url, 'pg_dump')
        for path, digest in (('../outside', '0'*64), ('file', 'broken'), (None, '0'*64)):
            with self.assertRaises(ValueError):
                backup._validate_entry(path, digest)

    def test_cli_prints_success_or_sanitized_error(self):
        command = ['platform_pg_backup', 'backup', 'source', 'dest']
        output = StringIO()
        with patch.object(sys, 'argv', command), patch.object(backup, '_run', return_value={'files': 1}), redirect_stdout(output):
            backup.main()
        self.assertEqual(output.getvalue().strip(), '{"files":1}')
        errors = StringIO()
        with (
            patch.object(sys, 'argv', command),
            patch.object(backup, '_run', side_effect=ValueError('invalid')),
            redirect_stderr(errors),
            self.assertRaises(SystemExit) as exit_error,
        ):
            backup.main()
        self.assertEqual(exit_error.exception.code, 1)
        self.assertEqual(errors.getvalue().strip(), 'Backup or restore failed: invalid')

    async def test_notification_files_and_preview_restore_privately(self):
        import platform_pg_telegram as telegram
        import platform_pg_telegram_files as files
        import platform_pg_telegram_roles as roles
        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        source = self.root / 'notification-source'
        source.mkdir()
        key_path = self.root / 'notification-key'
        key_path.write_bytes(b'k' * 32)
        key_path.chmod(0o600)
        key = b'k' * 32
        await telegram.initialize_verifier(sessions, key)
        command_key = str(uuid4())
        body = {'fixture': 'value'}
        async def action(db):
            return await files.save_bytes(db, source, command_key, 'fake.txt', 'text/plain', b'private')
        status, uploaded = await roles.execute(sessions, key, command_key, 'fixture', body, action, success_status=201)
        self.assertEqual(status, 201)
        preview_id, revision = str(uuid4()), str(uuid4())
        operation_id, operation_revision = str(uuid4()), str(uuid4())
        s1_data = b'synthetic S1 attachment'
        s1_path = 's1-blobs/fixture.bin'
        s1_digest = hashlib.sha256(s1_data).hexdigest()
        (source / 's1-blobs').mkdir()
        (source / s1_path).write_bytes(s1_data)
        message_data = b'synthetic source message'
        message_digest = hashlib.sha256(message_data).hexdigest()
        (source / 'source.txt').write_bytes(message_data)
        observation, namespace, event, source_version, attachment, blob = (str(uuid4()) for _ in range(6))
        async with sessions.begin() as db:
            await db.execute(text("INSERT INTO chats(id,name) VALUES (1,'synthetic')"))
            await db.execute(text("""INSERT INTO messages(id,chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,1,'2026-11-23',1,'synthetic','source.txt',:digest,'2026-11-23')"""), {'digest': message_digest})
            await db.execute(text("""INSERT INTO s1_source_observation(id,archive_namespace,telegram_chat_id,telegram_message_id)
                VALUES (CAST(:id AS uuid),CAST(:ns AS uuid),'1','1')"""), {'id': observation, 'ns': namespace})
            await db.execute(text("""INSERT INTO s1_source_event(event_id,source_version_id,observation_id,message_id,
                archive_namespace,update_id,revision,current_state,original_request,original_result,registration_fingerprint)
                VALUES (CAST(:event AS uuid),CAST(:version AS uuid),CAST(:observation AS uuid),1,
                        CAST(:ns AS uuid),'1',1,'yes','{}','{}','synthetic')"""),
                {'event': event, 'version': source_version, 'observation': observation, 'ns': namespace})
            await db.execute(text("""INSERT INTO s1_source_attachment(attachment_version_id,attachment_id,source_version_id,name)
                VALUES (CAST(:attachment AS uuid),CAST(:id AS uuid),CAST(:version AS uuid),'fixture.bin')"""),
                {'attachment': attachment, 'id': str(uuid4()), 'version': source_version})
            await db.execute(text("""INSERT INTO s1_source_blob(blob_id,attachment_version_id,path,sha256,size)
                VALUES (CAST(:blob AS uuid),CAST(:attachment AS uuid),:path,:digest,:size)"""),
                {'blob': blob, 'attachment': attachment, 'path': s1_path, 'digest': s1_digest, 'size': len(s1_data)})
            bot_revision = await db.scalar(text('SELECT revision FROM telegram_bot_settings'))
            await db.execute(text("""INSERT INTO telegram_previews(preview_id,revision,bot_revision,snapshot,request_body)
                VALUES (CAST(:id AS uuid),CAST(:revision AS uuid),CAST(:bot AS uuid),'{}','{}')"""),
                {'id': preview_id, 'revision': revision, 'bot': bot_revision})
            await db.execute(text("""INSERT INTO telegram_operations(operation_id,command_key,preview_id,revision,bot_revision,snapshot)
                VALUES (CAST(:id AS uuid),CAST(:key AS uuid),CAST(:preview AS uuid),CAST(:revision AS uuid),:bot,
                        jsonb_build_object('revision',:revision,'recipients',jsonb_build_array()))"""),
                {'id': operation_id, 'key': str(uuid4()), 'preview': preview_id, 'revision': operation_revision, 'bot': str(bot_revision)})
        with patch.dict(os.environ, {'TRADING_TELEGRAM_HMAC_KEY_FILE': str(key_path)}):
            archive_dir = self.root / 'notification-backup'
            await backup.backup(sessions, url, source, archive_dir)
            dst_url, dst_engine, dst_sessions = await self._database()
            restored_root = self.root / 'notification-restored'
            await backup.restore(dst_sessions, dst_url, archive_dir, restored_root)
            self.assertEqual((restored_root / s1_path).read_bytes(), s1_data)
            self.assertEqual((restored_root / 'source.txt').read_bytes(), message_data)
            restored = await files.get_file(dst_sessions, restored_root, command_key=command_key)
            self.assertEqual(restored, uploaded)
            directory = restored_root / 'telegram-notification-files'
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            self.assertEqual(next(directory.iterdir()).stat().st_mode & 0o777, 0o600)
            new_key = str(uuid4())
            async def new_action(db):
                return await files.save_bytes(db, restored_root, new_key, 'new.txt', 'text/plain', b'new')
            self.assertEqual((await roles.execute(dst_sessions, key, new_key, 'new', {'x': 1}, new_action, success_status=201))[0], 201)
            async with dst_sessions() as db:
                restored_revision = await db.scalar(text('SELECT revision FROM telegram_previews WHERE preview_id=CAST(:id AS uuid)'), {'id': preview_id})
                self.assertNotEqual(str(restored_revision), revision)
                row = (await db.execute(text('SELECT revision,snapshot FROM telegram_operations WHERE operation_id=CAST(:id AS uuid)'), {'id': operation_id})).one()
                self.assertNotEqual(str(row.revision), operation_revision)
                self.assertEqual(row.snapshot['revision'], str(row.revision))
                guard = (await db.execute(text('SELECT state,restore_review FROM telegram_delivery_control'))).one()
                self.assertEqual((guard.state, guard.restore_review), ('quarantine', True))
            import platform_pg_telegram_worker as worker
            self.assertFalse(await worker.Worker(dst_engine, restored_root, None).start())
            status = await telegram.status(dst_sessions, False)
            self.assertEqual(status['quarantine']['delivery']['restrictions'], [
                {'scope': 'instance', 'reason': 'history_incomplete'},
                {'scope': 'instance', 'reason': 'owner_unconfirmed'},
                {'scope': 'instance', 'reason': 'restore_review'}])
            self.assertFalse(await worker.attest_stopped(dst_engine, actor_id='synthetic-operator',
                reason='old synthetic worker stopped; history not reviewed', stopped=True))
            status = await telegram.status(dst_sessions, False)
            self.assertEqual(status['quarantine']['delivery']['restrictions'], [
                {'scope': 'instance', 'reason': 'history_incomplete'},
                {'scope': 'instance', 'reason': 'restore_review'}])
            self.assertFalse(await worker.Worker(dst_engine, restored_root, None).start())

    async def test_full_backup_requires_offline_attestation_and_fences_worker(self):
        import platform_pg_telegram_worker as worker
        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        source = self.root / 'full-source'
        source.mkdir()
        with patch.dict(os.environ, {'TRADING_TELEGRAM_COLLECTOR_CONFIG': '', 'TRADING_TELEGRAM_ARCHIVE_REGISTRY': ''}):
            with self.assertRaisesRegex(ValueError, 'offline'):
                await backup.full_backup(sessions, url, source, self.root / 'no-attestation', stopped=False, reason='not stopped')
            runner = worker.Worker(engine, source, None)
            self.assertTrue(await runner.start())
            with self.assertRaisesRegex(ValueError, 'owner'):
                await backup.full_backup(sessions, url, source, self.root / 'busy', stopped=True, reason='synthetic')
            await runner.stop()
            target = self.root / 'full'
            result = await backup.full_backup(sessions, url, source, target, stopped=True, reason='synthetic shutdown')
            self.assertFalse(result['complete'])  # This synthetic fixture has no auth schema.
            manifest = json.loads((target / 'manifest.json').read_text())
            self.assertEqual(manifest['offline_reason'], 'synthetic shutdown')
            self.assertTrue(manifest['archives']['complete'])
            self.assertTrue(backup.archive_backup.verify(target / 'archives', manifest['archives']))

    async def test_full_bundle_restores_new_archive_roots_with_guard(self):
        import base64
        import platform_pg_telegram as telegram
        url, engine, sessions = await self._database()
        await migrate.migrate(engine)
        import asyncio
        migration_env = {**os.environ, 'OTC_DATABASE_URL': url.render_as_string(hide_password=False),
                         'OTC_DATABASE_SCHEMA': 'auth', 'OTC_APP_ENV': 'dev', 'OTC_MIGRATION_ENVIRONMENT': 'dev'}
        migration = await asyncio.to_thread(subprocess.run, [sys.executable, '-m', 'alembic', '-c', 'portals/backend/alembic.ini', 'upgrade', 'head'],
                                            env=migration_env, capture_output=True, text=True)
        self.assertEqual(migration.returncode, 0, migration.stderr)
        source = self.root / 'full-application'
        source.mkdir()
        old = self.root / 'old-history'; old.mkdir()
        active = self.root / 'old-active'; active.mkdir()
        (old / 'event.json').write_bytes(b'{"old":"fake"}')
        (active / 'attachment.bin').write_bytes(b'fake bytes')
        old_ns, active_ns = str(uuid4()), str(uuid4())
        def private(name, value):
            path = self.root / name
            path.write_bytes(value)
            path.chmod(0o600)
            return str(path)
        token = private('full-token', b'42:fake')
        secret = private('full-secret', base64.urlsafe_b64encode(b'a' * 32).rstrip(b'='))
        hmac_path = private('full-hmac', b'k' * 32)
        webhook = private('full-webhook', b'{"version":1,"bots":{}}')
        guard = private('full-guard', b'{"version":1,"restore_review":false}')
        config = {'bot_id': '42', 'endpoint': 'https://example.invalid/webhook', 'allowed_updates': ['message'],
                  'token_file': token, 'secret_file': secret, 'registry': webhook, 'lock': webhook + '.lock',
                  'restore_guard': guard, 'archive_namespace': active_ns, 'archive_root': str(active)}
        config_path = private('full-config', json.dumps(config).encode())
        def archive_registry(name, roots):
            return private(name, json.dumps({'version': 1, 'archives': [
                {'archive_namespace': old_ns, 'root': str(roots[0]), 'label': 'old', 'role': 'historical'},
                {'archive_namespace': active_ns, 'root': str(roots[1]), 'label': 'active', 'role': 'active'}]}).encode())
        registry_path = archive_registry('full-archives', (old, active))
        env = {'TRADING_TELEGRAM_HMAC_KEY_FILE': hmac_path, 'TRADING_TELEGRAM_COLLECTOR_CONFIG': config_path,
               'TRADING_TELEGRAM_ARCHIVE_REGISTRY': registry_path, 'OTC_TOTP_SECRET_WRAP_KEY': 'synthetic-totp-key-' + 'x' * 32,
               'OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS': 'synthetic-old-' + 'y' * 32}
        with patch.dict(os.environ, env):
            with self.assertRaisesRegex(ValueError, 'overlaps'):
                await backup.full_backup(sessions, url, source, active / 'invalid-backup', stopped=True, reason='synthetic')
            from app.infrastructure.config.settings import Settings
            from app.infrastructure.security.secret_protector import SecretProtector
            old_protector = SecretProtector(Settings(_env_file=None, totp_secret_wrap_key=env['OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS'],
                                                      totp_secret_previous_wrap_keys=''))
            protected = old_protector.protect('SYNTHETIC-TOTP')
            async with sessions.begin() as db:
                await db.execute(text('''INSERT INTO auth.admin_users(id,email,email_normalized,role,status,totp_secret,totp_enabled)
                    VALUES (CAST(:id AS uuid),'fake@example.invalid','fake@example.invalid','platform_admin','active',:secret,TRUE)'''),
                    {'id': str(uuid4()), 'secret': protected})
            await telegram.initialize_verifier(sessions, telegram.load_key())
            with patch.dict(os.environ, {'OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS': 'wrong-previous-' + 'z' * 32}):
                with self.assertRaisesRegex(ValueError, 'TOTP'):
                    await backup.full_backup(sessions, url, source, self.root / 'bad-totp-bundle', stopped=True, reason='synthetic')
            bundle = self.root / 'complete-bundle'
            result = await backup.full_backup(sessions, url, source, bundle, stopped=True, reason='synthetic offline shutdown')
            self.assertTrue(result['complete'])
            self.assertEqual(result['archives'], 2)
            with patch.dict(os.environ, {'TRADING_TELEGRAM_COLLECTOR_CONFIG': '', 'TRADING_TELEGRAM_ARCHIVE_REGISTRY': ''}):
                unknown = await backup.full_backup(sessions, url, source, self.root / 'unknown-collector-bundle', stopped=True, reason='synthetic')
                self.assertFalse(unknown['complete'])
            self.assertEqual((bundle / 'totp-keys.json').stat().st_mode & 0o777, 0o600)
            unavailable = self.root / 'temporarily-unavailable'
            active.rename(unavailable)
            try:
                omitted_bundle = self.root / 'omitted-bundle'
                omitted = await backup.full_backup(sessions, url, source, omitted_bundle, stopped=True, reason='synthetic')
                self.assertFalse(omitted['complete'])
                omitted_manifest = json.loads((omitted_bundle / 'manifest.json').read_text())
                self.assertEqual(next(i for i in omitted_manifest['archives']['items'] if i['archive_namespace'] == active_ns)['state'], 'omitted')
                incomplete_url, _, incomplete_sessions = await self._database()
                with self.assertRaisesRegex(ValueError, 'complete offline bundle'):
                    await backup.full_restore(incomplete_sessions, incomplete_url, omitted_bundle, self.root / 'incomplete-restored')
            finally:
                unavailable.rename(active)
            import hashlib
            import shutil
            altered = self.root / 'wrong-key-bundle'
            shutil.copytree(bundle, altered)
            key_file = altered / 'totp-keys.json'
            key_data = json.loads(key_file.read_text())
            key_data['previous'] = 'wrong-previous-' + 'z' * 32
            key_file.write_text(json.dumps(key_data, separators=(',', ':')))
            altered_manifest = json.loads((altered / 'manifest.json').read_text())
            altered_manifest['totp_keys_sha256'] = hashlib.sha256(key_file.read_bytes()).hexdigest()
            (altered / 'manifest.json').write_text(json.dumps(altered_manifest))
            bad_old = self.root / 'bad-history'; bad_old.mkdir()
            bad_active = self.root / 'bad-active'; bad_active.mkdir()
            bad_webhook = private('bad-webhook', b'{"version":1,"bots":{}}')
            bad_guard = private('bad-guard', b'{"version":1,"restore_review":false}')
            bad_config = {**config, 'registry': bad_webhook, 'lock': bad_webhook + '.lock',
                          'restore_guard': bad_guard, 'archive_root': str(bad_active)}
            bad_config_path = private('bad-config', json.dumps(bad_config).encode())
            bad_registry = archive_registry('bad-archives', (bad_old, bad_active))
            bad_url, _, bad_sessions = await self._database()
            with patch.dict(os.environ, {'TRADING_TELEGRAM_COLLECTOR_CONFIG': bad_config_path,
                                        'TRADING_TELEGRAM_ARCHIVE_REGISTRY': bad_registry,
                                        'OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS': key_data['previous']}):
                with self.assertRaisesRegex(RuntimeError, 'Keep the target database offline'):
                    await backup.full_restore(bad_sessions, bad_url, altered, self.root / 'bad-restored')
                self.assertFalse((self.root / 'bad-restored').exists())
                self.assertTrue(json.loads(Path(bad_guard).read_text())['restore_review'])
            new_old = self.root / 'new-history'; new_old.mkdir()
            new_active = self.root / 'new-active'; new_active.mkdir()
            new_webhook = private('new-webhook', b'{"version":1,"bots":{}}')
            new_guard = private('new-guard', b'{"version":1,"restore_review":false}')
            new_config = {**config, 'registry': new_webhook, 'lock': new_webhook + '.lock',
                          'restore_guard': new_guard, 'archive_root': str(new_active)}
            new_config_path = private('new-config', json.dumps(new_config).encode())
            new_registry = archive_registry('new-archives', (new_old, new_active))
            dst_url, _, dst_sessions = await self._database()
            with patch.dict(os.environ, {'TRADING_TELEGRAM_COLLECTOR_CONFIG': new_config_path, 'TRADING_TELEGRAM_ARCHIVE_REGISTRY': new_registry}):
                (new_old / 'existing').write_text('do not overwrite')
                with self.assertRaisesRegex(ValueError, 'not empty'):
                    await backup.full_restore(dst_sessions, dst_url, bundle, self.root / 'not-empty')
                (new_old / 'existing').unlink()
                saved_archive_file = bundle / 'archives' / old_ns / 'event.json'
                original_event = saved_archive_file.read_bytes()
                saved_archive_file.write_bytes(b'tampered')
                with self.assertRaisesRegex(ValueError, 'differs'):
                    await backup.full_restore(dst_sessions, dst_url, bundle, self.root / 'tampered-archive')
                saved_archive_file.write_bytes(original_event)
                with patch.dict(os.environ, {'OTC_TOTP_SECRET_WRAP_KEY': 'incorrect-' + 'x' * 32}):
                    with self.assertRaisesRegex(ValueError, 'TOTP'):
                        await backup.full_restore(dst_sessions, dst_url, bundle, self.root / 'wrong-key')
                result = await backup.full_restore(dst_sessions, dst_url, bundle, self.root / 'full-restored')
                self.assertTrue(result['complete'])
                self.assertEqual(result['revoked_sessions'], 0)
                self.assertEqual((new_old / 'event.json').read_bytes(), b'{"old":"fake"}')
                self.assertEqual((new_active / 'attachment.bin').read_bytes(), b'fake bytes')
                self.assertTrue(json.loads(Path(new_guard).read_text())['restore_review'])
                status = await telegram.status(dst_sessions, False)
                self.assertEqual(status['quarantine']['delivery']['state'], 'restricted')

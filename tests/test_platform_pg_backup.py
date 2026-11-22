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
            with self.assertRaisesRegex(ValueError, 'interrupted'):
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
            with self.assertRaisesRegex(OSError, 'interrupted publication'):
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
